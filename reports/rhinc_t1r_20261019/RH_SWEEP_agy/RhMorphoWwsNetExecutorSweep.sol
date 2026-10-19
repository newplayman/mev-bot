// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.26;

interface IRhToken {
    function balanceOf(address) external view returns (uint256);
    function allowance(address, address) external view returns (uint256);
    function approve(address, uint256) external returns (bool);
    function transfer(address, uint256) external returns (bool);
}
interface IRhWrapped { function unwrap(uint256) external returns (uint256); }
interface IRhStaking { function unstake(address, uint256) external returns (uint256); }
interface IRhPair {
    function token0() external view returns (address);
    function token1() external view returns (address);
    function factory() external view returns (address);
    function getReserves() external view returns (uint112, uint112, uint32);
    function swap(uint256, uint256, address, bytes calldata) external;
}
interface IRhFactory { function getPair(address, address) external view returns (address); }
interface IRhMorpho {
    struct MarketParams { address loanToken; address collateralToken; address oracle; address irm; uint256 lltv; }
    function idToMarketParams(bytes32) external view returns (MarketParams memory);
    function liquidate(MarketParams calldata, address, uint256, uint256, bytes calldata)
        external returns (uint256 seizedAssets, uint256 repaidAssets);
}

/// @notice Offline research candidate, not a production-security attestation.
/// @dev Only the observed Morpho -> unwrap -> unstake -> taxed NET/V2 exit.
///      The 997/1000 V2 quote is a candidate assumption until real fork acceptance.
///      Profit is paid only to the immutable owner after all obligations settle.
///      Includes owner sweep to resolve dust denial-of-service without relaxing execute zero-balance checks.
contract RhMorphoWwsNetExecutorSweep {
    address public constant MORPHO = 0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010;
    address public constant USDG = 0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168;
    address public constant WWSNET = 0x63C12667638f2Ae6fC6ae09B43D98Ec84a8586eA;
    address public constant WSNET = 0xb773ec2C326B7f98a5a83fc098825492F020a4c7;
    address public constant NET = 0xCA9c78Dd337A67F6e0077F65F5E9218719d30eDf;
    address public constant STAKING = 0xB078cc304A0B264C5F3680DC0488954ACcd02E87;
    address public constant PAIR = 0x59F95461E68e0c77605299791E1449f175165B54;
    address public constant FACTORY = 0x8bcEaA40B9AcdfAedF85AdF4FF01F5Ad6517937f;
    address public constant ORACLE = 0xCDE9599059f8Ae6D6B9F33A0aF7877827ec75F16;
    address public constant IRM = 0x2BD3d5965B26B51814AC95127B2b80dD6CcC0fa1;
    bytes32 public constant MARKET_ID = 0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589;
    uint256 public constant LLTV = 625000000000000000;
    uint256 public constant CHAIN_ID = 4663;
    address public immutable owner;
    bytes32 public immutable targetCodeIdentity;
    enum Session { Idle, AwaitingCallback, CallbackRunning, CallbackComplete }
    Session public session;
    uint256 public executionNonce;
    bytes32 private sessionTag;
    uint256 private callbackDebt;
    uint256 private callbackOutput;
    uint256 private callbackCollateral;
    uint256 private callbackNetInput;
    uint256 private callbackPairReceived;

    error Unauthorized();
    error WrongChain();
    error InvalidIdentity();
    error InvalidSession();
    error InvalidParameters();
    error PreexistingBalance(address token, uint256 balance);
    error TokenOperationFailed();
    error EmptyCollateral();
    error ResidualBalance(address token, uint256 balance);
    error DirtyPairBalance();
    error DebtNotRepaid();
    error ProfitBelowMinimum(uint256 actual, uint256 minimum);
    error PayoutMismatch();
    event Executed(address indexed borrower, uint256 repaidShares, uint256 collateralReceived,
        uint256 netSent, uint256 pairReceived, uint256 debtPaid, uint256 usdOutput, uint256 usdProfit);
    event Swept(address indexed token, address indexed recipient, uint256 amount);

    constructor(address owner_) {
        if (block.chainid != CHAIN_ID) revert WrongChain();
        if (owner_ == address(0)) revert InvalidParameters();
        owner = owner_;
        _verifyProtocolIdentity();
        targetCodeIdentity = _codeIdentity();
    }

    function marketParams() public pure returns (IRhMorpho.MarketParams memory) {
        return IRhMorpho.MarketParams(USDG, WWSNET, ORACLE, IRM, LLTV);
    }

    function execute(address borrower, uint256 repaidShares, uint256 minProfit)
        external returns (uint256 profit)
    {
        if (msg.sender != owner) revert Unauthorized();
        if (block.chainid != CHAIN_ID) revert WrongChain();
        if (session != Session.Idle) revert InvalidSession();
        if (borrower == address(0) || repaidShares == 0 || minProfit == 0) revert InvalidParameters();
        if (_codeIdentity() != targetCodeIdentity) revert InvalidIdentity();
        _verifyProtocolIdentity();
        _requireZero(USDG, true); _requireZero(WWSNET, true);
        _requireZero(WSNET, true); _requireZero(NET, true);
        if (IRhToken(USDG).allowance(address(this), MORPHO) != 0 ||
            IRhToken(WSNET).allowance(address(this), STAKING) != 0) revert InvalidIdentity();
        uint256 ownerBaseline = IRhToken(USDG).balanceOf(owner);
        sessionTag = keccak256(abi.encode(address(this), borrower, repaidShares, minProfit, executionNonce++));
        session = Session.AwaitingCallback;
        (uint256 seized, uint256 repaid) = IRhMorpho(MORPHO).liquidate(
            marketParams(), borrower, 0, repaidShares, abi.encode(sessionTag));
        if (session != Session.CallbackComplete || repaid != callbackDebt ||
            seized != callbackCollateral) revert DebtNotRepaid();
        // Exact debit proves a returning lender did not silently skip repayment.
        profit = IRhToken(USDG).balanceOf(address(this));
        if (callbackOutput < callbackDebt || profit != callbackOutput - callbackDebt) revert DebtNotRepaid();
        _approve(USDG, MORPHO, 0);
        _approve(WSNET, STAKING, 0);
        _requireZero(WWSNET, false); _requireZero(WSNET, false); _requireZero(NET, false);
        if (profit < minProfit) revert ProfitBelowMinimum(profit, minProfit);
        // Keep the session locked until the fixed recipient's actual cash delta
        // is verified. A taxed or unsuccessful payout reverts the whole chain.
        _transfer(USDG, owner, profit);
        if (IRhToken(USDG).balanceOf(address(this)) != 0 ||
            IRhToken(USDG).balanceOf(owner) != ownerBaseline + profit) revert PayoutMismatch();
        emit Executed(borrower, repaidShares, callbackCollateral, callbackNetInput,
            callbackPairReceived, repaid, callbackOutput, profit);
        session = Session.Idle;
        delete sessionTag; delete callbackDebt; delete callbackOutput;
        delete callbackCollateral; delete callbackNetInput; delete callbackPairReceived;
    }

    function sweep(address token) external returns (uint256 amount) {
        if (session != Session.Idle) revert InvalidSession();
        if (msg.sender != owner) revert Unauthorized();
        if (block.chainid != CHAIN_ID) revert WrongChain();
        if (token != USDG && token != WWSNET && token != WSNET && token != NET) revert InvalidParameters();
        amount = IRhToken(token).balanceOf(address(this));
        if (amount > 0) {
            _transfer(token, owner, amount);
        }
        emit Swept(token, owner, amount);
    }

    function onMorphoLiquidate(uint256 repaidAssets, bytes calldata data) external {
        if (msg.sender != MORPHO) revert Unauthorized();
        if (session != Session.AwaitingCallback || data.length != 32 ||
            abi.decode(data, (bytes32)) != sessionTag || repaidAssets == 0) revert InvalidSession();
        session = Session.CallbackRunning;
        callbackDebt = repaidAssets;
        callbackCollateral = IRhToken(WWSNET).balanceOf(address(this));
        if (callbackCollateral == 0) revert EmptyCollateral();
        IRhWrapped(WWSNET).unwrap(callbackCollateral);
        _requireZero(WWSNET, false);
        uint256 wsAmount = IRhToken(WSNET).balanceOf(address(this));
        if (wsAmount == 0) revert EmptyCollateral();
        _approve(WSNET, STAKING, wsAmount);
        IRhStaking(STAKING).unstake(address(this), wsAmount);
        _approve(WSNET, STAKING, 0);
        _requireZero(WSNET, false);
        uint256 netAmount = IRhToken(NET).balanceOf(address(this));
        if (netAmount == 0) revert EmptyCollateral();
        (uint112 reserveOut, uint112 reserveIn,) = IRhPair(PAIR).getReserves();
        if (reserveOut == 0 || reserveIn == 0 ||
            IRhToken(NET).balanceOf(PAIR) != reserveIn || IRhToken(USDG).balanceOf(PAIR) != reserveOut)
            revert DirtyPairBalance();
        _transfer(NET, PAIR, netAmount);
        uint256 actualIn = IRhToken(NET).balanceOf(PAIR) - uint256(reserveIn);
        if (actualIn == 0) revert EmptyCollateral();
        uint256 withFee = actualIn * 997;
        uint256 output = withFee * uint256(reserveOut) / (uint256(reserveIn) * 1000 + withFee);
        if (output == 0) revert EmptyCollateral();
        IRhPair(PAIR).swap(output, 0, address(this), "");
        callbackOutput = IRhToken(USDG).balanceOf(address(this));
        callbackNetInput = netAmount;
        callbackPairReceived = actualIn;
        if (callbackOutput < repaidAssets) revert DebtNotRepaid();
        _approve(USDG, MORPHO, repaidAssets);
        session = Session.CallbackComplete;
    }

    function _verifyProtocolIdentity() private view {
        if (keccak256(abi.encode(IRhMorpho(MORPHO).idToMarketParams(MARKET_ID))) !=
            keccak256(abi.encode(marketParams())) || IRhPair(PAIR).token0() != USDG ||
            IRhPair(PAIR).token1() != NET || IRhPair(PAIR).factory() != FACTORY ||
            IRhFactory(FACTORY).getPair(USDG, NET) != PAIR) revert InvalidIdentity();
    }

    function _codeIdentity() private view returns (bytes32) {
        address[10] memory targets = [MORPHO, USDG, WWSNET, WSNET, NET, STAKING, PAIR, FACTORY, ORACLE, IRM];
        bytes32[10] memory hashes;
        for (uint256 i; i < targets.length; ++i) {
            if (targets[i].code.length == 0) revert InvalidIdentity();
            hashes[i] = targets[i].codehash;
        }
        return keccak256(abi.encode(hashes));
    }

    function _requireZero(address token, bool initial) private view {
        uint256 amount = IRhToken(token).balanceOf(address(this));
        if (amount != 0) {
            if (initial) revert PreexistingBalance(token, amount);
            revert ResidualBalance(token, amount);
        }
    }
    function _approve(address token, address spender, uint256 amount) private {
        if (!IRhToken(token).approve(spender, amount)) revert TokenOperationFailed();
        if (IRhToken(token).allowance(address(this), spender) != amount) revert TokenOperationFailed();
    }
    function _transfer(address token, address to, uint256 amount) private {
        if (!IRhToken(token).transfer(to, amount)) revert TokenOperationFailed();
    }
}
