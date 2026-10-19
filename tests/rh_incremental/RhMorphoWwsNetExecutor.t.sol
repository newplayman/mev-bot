// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.26;

import "../../contracts/RhMorphoWwsNetExecutor.sol";

interface VmRh {
    function chainId(uint256) external;
    function etch(address, bytes calldata) external;
    function prank(address) external;
    function expectRevert(bytes4) external;
    function expectPartialRevert(bytes4) external;
    function expectRevert() external;
    function envOr(string calldata, string calldata) external returns (string memory);
    function envBytes(string calldata) external returns (bytes memory);
    function createSelectFork(string calldata, bytes32) external returns (uint256);
    function createSelectFork(string calldata, uint256) external returns (uint256);
    function warp(uint256) external;
    function skip(bool) external;
}

library RhAddresses {
    address internal constant MORPHO = 0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010;
    address internal constant USDG = 0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168;
    address internal constant WWS = 0x63C12667638f2Ae6fC6ae09B43D98Ec84a8586eA;
    address internal constant WS = 0xb773ec2C326B7f98a5a83fc098825492F020a4c7;
    address internal constant NET = 0xCA9c78Dd337A67F6e0077F65F5E9218719d30eDf;
    address internal constant STAKING = 0xB078cc304A0B264C5F3680DC0488954ACcd02E87;
    address internal constant PAIR = 0x59F95461E68e0c77605299791E1449f175165B54;
    address internal constant FACTORY = 0x8bcEaA40B9AcdfAedF85AdF4FF01F5Ad6517937f;
    address internal constant ORACLE = 0xCDE9599059f8Ae6D6B9F33A0aF7877827ec75F16;
    address internal constant IRM = 0x2BD3d5965B26B51814AC95127B2b80dD6CcC0fa1;
}

interface IRhGasQuotePool {
    function swap(address recipient, bool zeroForOne, int256 amountSpecified,
        uint160 sqrtPriceLimitX96, bytes calldata data) external returns (int256 amount0, int256 amount1);
}

/// @notice Read-only eth_call/state-override quote for USDG needed to obtain exact WETH output.
/// @dev The fixed pool has WETH token0 and USDG token1. The callback always reverts;
///      no token payment, approval or retained swap is possible through this helper.
contract RhGasUsdQuote {
    address public constant POOL = address(bytes20(hex"52e65b17fb6e5ba00ed806f37afcd2daa50271ca"));
    uint160 private constant MAX_SQRT_RATIO = 1461446703485210103287273052203988822378723970342;
    bool private active;
    uint256 private expectedOutput;

    error InvalidQuoteContext();
    error UnauthorizedCallback();
    error InvalidQuoteDelta();
    error UnexpectedSwapSuccess();
    error UnexpectedQuoteFailure(bytes reason);
    error QuotedUsdInput(uint256 amount);

    function quote(uint256 outputWei) external returns (uint256 usdgInput) {
        if (active || outputWei == 0 || outputWei > uint256(type(int256).max)) revert InvalidQuoteContext();
        active = true;
        expectedOutput = outputWei;
        try IRhGasQuotePool(POOL).swap(address(this), false, -int256(outputWei),
            MAX_SQRT_RATIO - 1, abi.encode(outputWei)) returns (int256, int256) {
            revert UnexpectedSwapSuccess();
        } catch (bytes memory reason) {
            active = false;
            delete expectedOutput;
            if (reason.length != 36 || bytes4(reason) != QuotedUsdInput.selector)
                revert UnexpectedQuoteFailure(reason);
            assembly { usdgInput := mload(add(reason, 36)) }
            if (usdgInput == 0) revert InvalidQuoteDelta();
        }
    }

    function uniswapV3SwapCallback(int256 amount0Delta, int256 amount1Delta, bytes calldata data) external view {
        if (msg.sender != POOL) revert UnauthorizedCallback();
        if (!active || data.length != 32 || abi.decode(data, (uint256)) != expectedOutput)
            revert InvalidQuoteContext();
        if (amount0Delta != -int256(expectedOutput) || amount1Delta <= 0) revert InvalidQuoteDelta();
        revert QuotedUsdInput(uint256(amount1Delta));
    }
}

contract RhGasUsdQuoteOfflineTest {
    VmRh private constant vm = VmRh(address(uint160(uint256(keccak256("hevm cheat code")))));

    function test_quoteCallbackRejectsForgedSender() public {
        RhGasUsdQuote helper = new RhGasUsdQuote();
        vm.expectRevert(RhGasUsdQuote.UnauthorizedCallback.selector);
        helper.uniswapV3SwapCallback(-1, 1, abi.encode(uint256(1)));
    }

    function test_quoteCallbackRejectsPoolWithoutActiveRequest() public {
        RhGasUsdQuote helper = new RhGasUsdQuote();
        vm.prank(helper.POOL());
        vm.expectRevert(RhGasUsdQuote.InvalidQuoteContext.selector);
        helper.uniswapV3SwapCallback(-1, 1, abi.encode(uint256(1)));
    }
}

/// @dev SYNTHETIC ONLY. etch/mint below are never used by the real fork suite.
contract RhSyntheticToken {
    mapping(address => uint256) public balanceOf;
    mapping(address => mapping(address => uint256)) public allowance;
    address public payoutReceiver;
    bool public rejectPayout;
    uint256 public payoutTaxBps;
    function setPayoutBehavior(address receiver, bool reject, uint256 taxBps) external {
        payoutReceiver = receiver; rejectPayout = reject; payoutTaxBps = taxBps;
    }
    function mint(address to, uint256 amount) external { balanceOf[to] += amount; }
    function approve(address to, uint256 amount) external returns (bool) {
        allowance[msg.sender][to] = amount; return true;
    }
    function transfer(address to, uint256 amount) external returns (bool) {
        _transfer(msg.sender, to, amount); return true;
    }
    function transferFrom(address from, address to, uint256 amount) external returns (bool) {
        require(allowance[from][msg.sender] >= amount, "ALLOWANCE");
        allowance[from][msg.sender] -= amount; _transfer(from, to, amount); return true;
    }
    function _transfer(address from, address to, uint256 amount) internal {
        require(to != payoutReceiver || !rejectPayout, "PAYOUT_REJECTED");
        require(balanceOf[from] >= amount, "BALANCE");
        balanceOf[from] -= amount;
        uint256 fee = address(this) == RhAddresses.NET && to == RhAddresses.PAIR ? amount / 20 : 0;
        if (to == payoutReceiver) fee += amount * payoutTaxBps / 10000;
        balanceOf[to] += amount - fee;
    }
    function unwrap(uint256 amount) external returns (uint256) {
        require(balanceOf[msg.sender] >= amount, "WRAP_BALANCE");
        balanceOf[msg.sender] -= amount;
        RhSyntheticToken(RhAddresses.WS).mint(msg.sender, amount);
        return amount;
    }
}

contract RhSyntheticStaking {
    function unstake(address to, uint256 amount) external returns (uint256) {
        RhSyntheticToken(RhAddresses.WS).transferFrom(msg.sender, address(this), amount);
        RhSyntheticToken(RhAddresses.NET).mint(to, amount);
        return amount;
    }
}

contract RhSyntheticPair {
    uint112 private reserve0;
    uint112 private reserve1;
    function token0() external pure returns (address) { return RhAddresses.USDG; }
    function token1() external pure returns (address) { return RhAddresses.NET; }
    function factory() external pure returns (address) { return RhAddresses.FACTORY; }
    function sync() public {
        reserve0 = uint112(IRhToken(RhAddresses.USDG).balanceOf(address(this)));
        reserve1 = uint112(IRhToken(RhAddresses.NET).balanceOf(address(this)));
    }
    function getReserves() external view returns (uint112, uint112, uint32) { return (reserve0, reserve1, 0); }
    function swap(uint256 output, uint256 output1, address to, bytes calldata data) external {
        require(output1 == 0 && data.length == 0, "FIXED_EXIT");
        uint256 actualIn = IRhToken(RhAddresses.NET).balanceOf(address(this)) - reserve1;
        uint256 maxOut = actualIn * 997 * reserve0 / (uint256(reserve1) * 1000 + actualIn * 997);
        require(output <= maxOut, "K");
        RhSyntheticToken(RhAddresses.USDG).transfer(to, output);
        sync();
    }
}
contract RhSyntheticFactory {
    function getPair(address a, address b) external pure returns (address) {
        return a == RhAddresses.USDG && b == RhAddresses.NET ? RhAddresses.PAIR : address(0);
    }
}
interface IRhLiquidationCallback { function onMorphoLiquidate(uint256, bytes calldata) external; }
contract RhSyntheticMorpho {
    uint256 public mode;
    function setMode(uint256 value) external { mode = value; }
    function idToMarketParams(bytes32) external pure returns (IRhMorpho.MarketParams memory) {
        return IRhMorpho.MarketParams(RhAddresses.USDG, RhAddresses.WWS, RhAddresses.ORACLE,
                                     RhAddresses.IRM, 625000000000000000);
    }
    function liquidate(IRhMorpho.MarketParams calldata, address, uint256, uint256, bytes calldata data)
        external returns (uint256 seized, uint256 debt)
    {
        require(mode != 2, "NOT_LIQUIDATABLE_OR_ALREADY_LIQUIDATED");
        seized = 100000000; debt = 1000000000;
        RhSyntheticToken(RhAddresses.WWS).mint(msg.sender, seized);
        IRhLiquidationCallback(msg.sender).onMorphoLiquidate(debt, mode == 3 ? abi.encode(bytes32(0)) : data);
        if (mode == 4) IRhLiquidationCallback(msg.sender).onMorphoLiquidate(debt, data);
        if (mode != 1) RhSyntheticToken(RhAddresses.USDG).transferFrom(msg.sender, address(this), debt);
    }
}

/// @notice Offline control-flow and rollback tests. All positive balances are SYNTHETIC.
contract RhMorphoWwsNetExecutorSyntheticTest {
    VmRh private constant vm = VmRh(address(uint160(uint256(keccak256("hevm cheat code")))));
    RhMorphoWwsNetExecutor private executor;

    function setUp() public {
        vm.chainId(4663);
        bytes memory tokenCode = address(new RhSyntheticToken()).code;
        vm.etch(RhAddresses.USDG, tokenCode); vm.etch(RhAddresses.WWS, tokenCode);
        vm.etch(RhAddresses.WS, tokenCode); vm.etch(RhAddresses.NET, tokenCode);
        vm.etch(RhAddresses.STAKING, address(new RhSyntheticStaking()).code);
        vm.etch(RhAddresses.PAIR, address(new RhSyntheticPair()).code);
        vm.etch(RhAddresses.FACTORY, address(new RhSyntheticFactory()).code);
        vm.etch(RhAddresses.MORPHO, address(new RhSyntheticMorpho()).code);
        vm.etch(RhAddresses.ORACLE, hex"00"); vm.etch(RhAddresses.IRM, hex"00");
        RhSyntheticToken(RhAddresses.USDG).mint(RhAddresses.PAIR, 1000000000000);
        RhSyntheticToken(RhAddresses.NET).mint(RhAddresses.PAIR, 1000000000);
        RhSyntheticPair(RhAddresses.PAIR).sync();
        executor = new RhMorphoWwsNetExecutor(address(this));
    }
    function _assertZero(address token) private view {
        require(IRhToken(token).balanceOf(address(executor)) == 0, "RESIDUAL");
    }
    function test_SYNTHETIC_zeroAssetClosureWithActualTaxInput() public {
        uint256 profit = executor.execute(address(0x1234), 100, 1);
        uint256 actualIn = 100000000 * 95 / 100;
        uint256 output = actualIn * 997 * 1000000000000 / (1000000000 * 1000 + actualIn * 997);
        require(profit == output - 1000000000, "ACTUAL_TAX_INPUT_NOT_USED");
        require(IRhToken(RhAddresses.USDG).balanceOf(address(executor)) == 0, "PROFIT_NOT_PAID");
        require(IRhToken(RhAddresses.USDG).balanceOf(address(this)) == profit, "OWNER_CASH_DELTA");
        require(IRhToken(RhAddresses.USDG).balanceOf(RhAddresses.MORPHO) == 1000000000, "DEBT");
        _assertZero(RhAddresses.WWS); _assertZero(RhAddresses.WS); _assertZero(RhAddresses.NET);
        require(IRhToken(RhAddresses.USDG).allowance(address(executor), RhAddresses.MORPHO) == 0, "APPROVAL");
        require(IRhToken(RhAddresses.WS).allowance(address(executor), RhAddresses.STAKING) == 0, "APPROVAL");
        require(executor.session() == RhMorphoWwsNetExecutor.Session.Idle, "SESSION");
    }
    function test_SYNTHETIC_profitThresholdRollsBackEverything() public {
        vm.expectPartialRevert(RhMorphoWwsNetExecutor.ProfitBelowMinimum.selector);
        executor.execute(address(0x1234), 100, type(uint256).max);
        _assertZero(RhAddresses.USDG); _assertZero(RhAddresses.WWS);
        require(IRhToken(RhAddresses.USDG).balanceOf(RhAddresses.MORPHO) == 0, "DEBT_NOT_ROLLED_BACK");
        require(executor.executionNonce() == 0, "NONCE_NOT_ROLLED_BACK");
    }
    function test_SYNTHETIC_payoutFailureRollsBackDebtAndProfit() public {
        RhSyntheticToken(RhAddresses.USDG).setPayoutBehavior(address(this), true, 0);
        vm.expectRevert(); executor.execute(address(0x1234), 100, 1);
        _assertZero(RhAddresses.USDG);
        require(IRhToken(RhAddresses.USDG).balanceOf(RhAddresses.MORPHO) == 0, "DEBT");
        require(IRhToken(RhAddresses.USDG).balanceOf(address(this)) == 0, "OWNER");
    }
    function test_SYNTHETIC_taxedPayoutRollsBackDebtAndProfit() public {
        RhSyntheticToken(RhAddresses.USDG).setPayoutBehavior(address(this), false, 100);
        vm.expectRevert(RhMorphoWwsNetExecutor.PayoutMismatch.selector);
        executor.execute(address(0x1234), 100, 1);
        require(IRhToken(RhAddresses.USDG).balanceOf(RhAddresses.MORPHO) == 0, "DEBT");
        require(IRhToken(RhAddresses.USDG).balanceOf(address(this)) == 0, "OWNER");
    }
    function test_unauthorizedCaller() public {
        vm.prank(address(0x5555)); vm.expectRevert(RhMorphoWwsNetExecutor.Unauthorized.selector);
        executor.execute(address(0x1234), 100, 1);
    }
    function test_forgedCallback() public {
        vm.expectRevert(RhMorphoWwsNetExecutor.Unauthorized.selector);
        executor.onMorphoLiquidate(1, abi.encode(bytes32(0)));
    }
    function test_morphoCallbackWithoutSession() public {
        vm.prank(RhAddresses.MORPHO); vm.expectRevert(RhMorphoWwsNetExecutor.InvalidSession.selector);
        executor.onMorphoLiquidate(1, abi.encode(bytes32(0)));
    }
    function test_SYNTHETIC_preexistingBalanceRejectedForEachAsset() public {
        address[4] memory tokens = [RhAddresses.USDG, RhAddresses.WWS, RhAddresses.WS, RhAddresses.NET];
        for (uint256 i; i < tokens.length; ++i) {
            RhMorphoWwsNetExecutor clean = new RhMorphoWwsNetExecutor(address(this));
            RhSyntheticToken(tokens[i]).mint(address(clean), 1);
            vm.expectPartialRevert(RhMorphoWwsNetExecutor.PreexistingBalance.selector);
            clean.execute(address(0x1234), 100, 1);
        }
    }
    function test_SYNTHETIC_unrepaidDebtRollsBack() public {
        RhSyntheticMorpho(RhAddresses.MORPHO).setMode(1);
        vm.expectRevert(RhMorphoWwsNetExecutor.DebtNotRepaid.selector);
        executor.execute(address(0x1234), 100, 1);
        _assertZero(RhAddresses.USDG); _assertZero(RhAddresses.WWS);
        require(executor.session() == RhMorphoWwsNetExecutor.Session.Idle, "SESSION_NOT_ROLLED_BACK");
    }
    function test_SYNTHETIC_competitionOrHealthyPositionFails() public {
        RhSyntheticMorpho(RhAddresses.MORPHO).setMode(2);
        vm.expectRevert(); executor.execute(address(0x1234), 100, 1);
        _assertZero(RhAddresses.USDG);
    }
    function test_SYNTHETIC_callbackPayloadTamperFails() public {
        RhSyntheticMorpho(RhAddresses.MORPHO).setMode(3);
        vm.expectRevert(RhMorphoWwsNetExecutor.InvalidSession.selector);
        executor.execute(address(0x1234), 100, 1);
    }
    function test_SYNTHETIC_duplicateCallbackFails() public {
        RhSyntheticMorpho(RhAddresses.MORPHO).setMode(4);
        vm.expectRevert(RhMorphoWwsNetExecutor.InvalidSession.selector);
        executor.execute(address(0x1234), 100, 1);
    }
    function test_wrongChainFails() public {
        vm.chainId(1); vm.expectRevert(RhMorphoWwsNetExecutor.WrongChain.selector);
        executor.execute(address(0x1234), 100, 1);
    }
}

/// @notice Real read-only archive fork. No etch/store/deal/mock oracle or funding.
/// @dev Run each historical case/test in a separate Forge process: this Forge version
///      can reuse a parent-block fork environment after a transaction-level fork.
contract RhMorphoWwsNetExecutorForkTest {
    VmRh private constant vm = VmRh(address(uint160(uint256(keccak256("hevm cheat code")))));
    bytes32 private constant REFERENCE_TX = 0x782646499fb194fc6b80ec8d90d11c08d479153aec297478b170765facd4f996;
    address private constant BORROWER = 0x4085Da9F593034720d12beC6F37FE6b2C21860B7;
    uint256 private constant REPAID_SHARES = 3013891260581158;
    uint256 private constant TARGET_TIMESTAMP = 1791523200; // Evidence tx blockTimestamp 0x6ac87980.
    address private constant PAPER_OWNER = 0xABbF75548DbB7839a70E80E9AE37E8F5AF84F431;
    struct HistoricalCase { bytes32 txHash; address borrower; uint256 repaidShares; }
    struct CaseObservation {
        uint256 blockNumber;
        uint256 timestamp;
        bool success;
        bytes revertData;
        uint256 ownerDelta;
        uint256 executeGas;
        bytes32 runtimeHash;
        uint256 oraclePrice;
    }
    event ForkEvidence(string scope, bool success, bytes failure, uint256 usdProfit, uint256 gasUsed);
    event PrefixGap(string reason, uint256 targetTransactionIndex);
    event DiagnosticState(string scope, uint256 blockNumber, uint256 timestamp,
        address target, bytes4 selector, bool success, bytes result);
    event CaseEvidence(uint256 index, bytes32 txHash, address borrower, uint256 blockNumber,
        uint256 timestamp, uint256 repaidShares, bool success, bytes revertData,
        uint256 ownerDelta, uint256 executeGas, bytes32 executorRuntimeHash, uint256 oraclePrice);
    event CasePreparationFailure(uint256 index, bytes32 txHash, bytes reason);
    event CaseOracleObservation(uint256 index, bool success, bytes result);
    event ExecutorRuntimeEvidence(string scope, address executor, address owner,
        uint256 blockNumber, uint256 timestamp, bytes runtime, bytes32 runtimeHash);

    function _select() private returns (bool exact) {
        string memory endpoint = vm.envOr("RH_RESEARCH_RPC", string(""));
        if (bytes(endpoint).length == 0) { vm.skip(true); return false; }
        try vm.createSelectFork(endpoint, REFERENCE_TX) returns (uint256) {
            exact = true;
        } catch {
            // Counterfactual: tx index 0 state effects have not been replayed.
            vm.createSelectFork(endpoint, 83906332);
            vm.warp(TARGET_TIMESTAMP);
            emit PrefixGap("COUNTERFACTUAL preblock with target timestamp; one prefix tx omitted", 1);
        }
        require(block.chainid == 4663, "CHAIN_ID");
        if (exact) {
            require(block.number == 83906333 && block.timestamp == TARGET_TIMESTAMP, "EXACT_CONTEXT");
            require(blockhash(83906332) == 0x2170cd1ce5e1469e9c42a4844c5aa528b50d07c44e79309f57de9ad9b6e76fa7,
                    "PARENT_HASH");
        }
    }
    function test_realZeroAssetsClosurePaysOwner() public {
        bool exact = _select();
        require(exact, "EXACT_PRETX_REQUIRED_FOR_CLOSURE");
        RhMorphoWwsNetExecutor executor = new RhMorphoWwsNetExecutor(address(this));
        uint256 startGas = gasleft();
        uint256 beforeOwner = IRhToken(RhAddresses.USDG).balanceOf(address(this));
        uint256 profit = executor.execute(BORROWER, REPAID_SHARES, 1);
            require(profit > 0, "NO_PROFIT");
            require(IRhToken(RhAddresses.USDG).balanceOf(address(executor)) == 0, "CASH");
            require(IRhToken(RhAddresses.USDG).balanceOf(address(this)) == beforeOwner + profit, "OWNER_CASH");
            require(IRhToken(RhAddresses.WWS).balanceOf(address(executor)) == 0, "COLLATERAL");
            require(IRhToken(RhAddresses.WS).balanceOf(address(executor)) == 0, "WS");
            require(IRhToken(RhAddresses.NET).balanceOf(address(executor)) == 0, "NET");
            emit ForkEvidence(exact ? "EXACT_PRETX_FORK_COUNTERFACTUAL" : "PREBLOCK_COUNTERFACTUAL",
                              true, "", profit, startGas - gasleft());
    }
    function test_realProfitMinimumOrUnderlyingFailureRollsBack() public {
        require(_select(), "EXACT_PRETX_REQUIRED_FOR_PROFIT_GATE");
        RhMorphoWwsNetExecutor executor = new RhMorphoWwsNetExecutor(address(this));
        vm.expectPartialRevert(RhMorphoWwsNetExecutor.ProfitBelowMinimum.selector);
        executor.execute(BORROWER, REPAID_SHARES, type(uint256).max);
        require(IRhToken(RhAddresses.USDG).balanceOf(address(executor)) == 0, "ROLLBACK");
    }
    function test_realAlreadyLiquidatedOrHealthyFails() public {
        string memory endpoint = vm.envOr("RH_RESEARCH_RPC", string(""));
        if (bytes(endpoint).length == 0) { vm.skip(true); return; }
        vm.createSelectFork(endpoint, 83906333); // Includes reference liquidation and following block prefix.
        RhMorphoWwsNetExecutor executor = new RhMorphoWwsNetExecutor(address(this));
        vm.expectRevert(); executor.execute(BORROWER, REPAID_SHARES, 1);
    }
    function test_realPreviousBlockReachabilityDiagnostic() public {
        string memory endpoint = vm.envOr("RH_RESEARCH_RPC", string(""));
        if (bytes(endpoint).length == 0) { vm.skip(true); return; }
        vm.createSelectFork(endpoint, 83906332);
        RhMorphoWwsNetExecutor executor = new RhMorphoWwsNetExecutor(address(this));
        uint256 beforeGas = gasleft();
        try executor.execute(BORROWER, REPAID_SHARES, 1) returns (uint256 profit) {
            emit ForkEvidence("PREVIOUS_BLOCK_END_DIAGNOSTIC_NOT_OWN_ARRIVAL", true, "", profit, beforeGas - gasleft());
        } catch (bytes memory reason) {
            emit ForkEvidence("PREVIOUS_BLOCK_END_DIAGNOSTIC_NOT_OWN_ARRIVAL", false, reason, 0, beforeGas - gasleft());
        }
    }

    function _diagnosticRead(string memory scope, address target, bytes memory data) private {
        (bool ok, bytes memory result) = target.staticcall(data);
        emit DiagnosticState(scope, block.number, block.timestamp, target, bytes4(data), ok, result);
    }

    function test_realTimeOnlyReachabilityDiagnostic() public {
        string memory endpoint = vm.envOr("RH_RESEARCH_RPC", string(""));
        if (bytes(endpoint).length == 0) { vm.skip(true); return; }
        vm.createSelectFork(endpoint, 83906332);
        vm.warp(TARGET_TIMESTAMP);
        require(block.chainid == 4663 && block.number == 83906332, "TIME_ONLY_CONTEXT");
        string memory scope = "TIME_ONLY_COUNTERFACTUAL";
        _diagnosticRead(scope, RhAddresses.ORACLE, abi.encodeWithSignature("price()"));
        _diagnosticRead(scope, RhAddresses.MORPHO,
            abi.encodeWithSignature("position(bytes32,address)",
                bytes32(0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589), BORROWER));
        _diagnosticRead(scope, RhAddresses.MORPHO,
            abi.encodeWithSignature("market(bytes32)",
                bytes32(0xaa586d26a6fe62d9c0f0948fede6e2130500ac7a655587447e2d4a37e6330589)));
        RhMorphoWwsNetExecutor executor = new RhMorphoWwsNetExecutor(PAPER_OWNER);
        uint256 beforeOwner = IRhToken(RhAddresses.USDG).balanceOf(PAPER_OWNER);
        vm.prank(PAPER_OWNER);
        uint256 beforeGas = gasleft();
        try executor.execute(BORROWER, REPAID_SHARES, 1) returns (uint256 profit) {
            uint256 executeGas = beforeGas - gasleft();
            require(IRhToken(RhAddresses.USDG).balanceOf(PAPER_OWNER) == beforeOwner + profit, "OWNER_CASH");
            _requireEmptyExecutor(executor);
            emit ForkEvidence(scope, true, "", profit, executeGas);
        } catch (bytes memory reason) {
            uint256 executeGas = beforeGas - gasleft();
            require(IRhToken(RhAddresses.USDG).balanceOf(PAPER_OWNER) == beforeOwner, "FAILURE_OWNER_CASH");
            emit ForkEvidence(scope, false, reason, 0, executeGas);
        }
    }

    function test_realHistoricalCasesDiagnostic() public {
        string memory endpoint = vm.envOr("RH_RESEARCH_RPC", string(""));
        string memory encoded = vm.envOr("RH_B_CASES", string(""));
        if (bytes(endpoint).length == 0 || bytes(encoded).length == 0) { vm.skip(true); return; }
        bytes memory rawCases = vm.envBytes("RH_B_CASES");
        if (rawCases.length == 0) { vm.skip(true); return; }
        HistoricalCase[] memory cases = abi.decode(rawCases, (HistoricalCase[]));
        if (cases.length == 0) { vm.skip(true); return; }
        for (uint256 i; i < cases.length; ++i) _runCase(endpoint, i, cases[i]);
    }

    function _runCase(string memory endpoint, uint256 index, HistoricalCase memory historical) private {
        CaseObservation memory observed;
        try vm.createSelectFork(endpoint, historical.txHash) returns (uint256) {} catch (bytes memory reason) {
            observed.revertData = reason;
            emit CasePreparationFailure(index, historical.txHash, reason);
            _emitCase(index, historical, observed);
            return;
        }
        require(block.chainid == 4663, "CHAIN_ID");
        require(PAPER_OWNER.code.length == 0, "PAPER_OWNER_NOT_EOA");
        observed.blockNumber = block.number;
        observed.timestamp = block.timestamp;
        RhMorphoWwsNetExecutor executor;
        try new RhMorphoWwsNetExecutor(PAPER_OWNER) returns (RhMorphoWwsNetExecutor created) {
            executor = created;
        } catch (bytes memory reason) {
            observed.revertData = reason;
            emit CasePreparationFailure(index, historical.txHash, reason);
            _emitCase(index, historical, observed);
            return;
        }
        observed.runtimeHash = address(executor).codehash;
        (bool oracleOk, bytes memory oracleResult) = RhAddresses.ORACLE.staticcall(abi.encodeWithSignature("price()"));
        emit CaseOracleObservation(index, oracleOk, oracleResult);
        if (oracleOk && oracleResult.length == 32) observed.oraclePrice = abi.decode(oracleResult, (uint256));
        uint256 beforeOwner = IRhToken(RhAddresses.USDG).balanceOf(PAPER_OWNER);
        vm.prank(PAPER_OWNER);
        uint256 beforeGas = gasleft();
        try executor.execute(historical.borrower, historical.repaidShares, 1) returns (uint256 profit) {
            observed.executeGas = beforeGas - gasleft();
            uint256 afterOwner = IRhToken(RhAddresses.USDG).balanceOf(PAPER_OWNER);
            require(afterOwner == beforeOwner + profit, "OWNER_CASH");
            _requireEmptyExecutor(executor);
            observed.ownerDelta = afterOwner - beforeOwner;
            observed.success = true;
        } catch (bytes memory reason) {
            observed.executeGas = beforeGas - gasleft();
            observed.revertData = reason;
            require(IRhToken(RhAddresses.USDG).balanceOf(PAPER_OWNER) == beforeOwner, "FAILURE_OWNER_CASH");
        }
        _emitCase(index, historical, observed);
    }

    function _emitCase(uint256 index, HistoricalCase memory historical, CaseObservation memory observed) private {
        emit CaseEvidence(index, historical.txHash, historical.borrower, observed.blockNumber,
            observed.timestamp, historical.repaidShares, observed.success, observed.revertData,
            observed.ownerDelta, observed.executeGas, observed.runtimeHash, observed.oraclePrice);
    }

    function _requireEmptyExecutor(RhMorphoWwsNetExecutor executor) private view {
        require(IRhToken(RhAddresses.USDG).balanceOf(address(executor)) == 0, "CASH");
        require(IRhToken(RhAddresses.WWS).balanceOf(address(executor)) == 0, "COLLATERAL");
        require(IRhToken(RhAddresses.WS).balanceOf(address(executor)) == 0, "WS");
        require(IRhToken(RhAddresses.NET).balanceOf(address(executor)) == 0, "NET");
    }

    function test_realExportRuntimeDiagnostic() public {
        if (bytes(vm.envOr("RH_B_EXPORT_RUNTIME", string(""))).length == 0) { vm.skip(true); return; }
        require(_select(), "EXACT_PRETX_REQUIRED_FOR_RUNTIME");
        require(PAPER_OWNER.code.length == 0, "PAPER_OWNER_NOT_EOA");
        RhMorphoWwsNetExecutor executor = new RhMorphoWwsNetExecutor(PAPER_OWNER);
        bytes memory runtime = address(executor).code;
        emit ExecutorRuntimeEvidence("EXACT_PRETX_FORK_COUNTERFACTUAL", address(executor), PAPER_OWNER,
            block.number, block.timestamp, runtime, keccak256(runtime));
    }

    /// @notice Explicit frozen shadow observation, not a winner-position replay.
    /// Run this test in its own Forge process (shared fork context is unsafe).
    function test_realShadowSnapshotDiagnostic() public {
        string memory endpoint = vm.envOr("RH_RESEARCH_RPC", string(""));
        if (bytes(endpoint).length == 0 || bytes(vm.envOr("RH_B_SNAPSHOT", string(""))).length == 0) {
            vm.skip(true); return;
        }
        (uint256 snapshotBlock, address borrower, uint256 shares) =
            abi.decode(vm.envBytes("RH_B_SNAPSHOT"), (uint256, address, uint256));
        vm.createSelectFork(endpoint, snapshotBlock);
        require(block.chainid == 4663 && block.number == snapshotBlock, "SNAPSHOT_CONTEXT");
        RhMorphoWwsNetExecutor executor = new RhMorphoWwsNetExecutor(PAPER_OWNER);
        uint256 beforeOwner = IRhToken(RhAddresses.USDG).balanceOf(PAPER_OWNER);
        vm.prank(PAPER_OWNER);
        uint256 beforeGas = gasleft();
        try executor.execute(borrower, shares, 1) returns (uint256 profit) {
            uint256 used = beforeGas - gasleft();
            require(IRhToken(RhAddresses.USDG).balanceOf(PAPER_OWNER) == beforeOwner + profit, "OWNER_CASH");
            _requireEmptyExecutor(executor);
            emit ForkEvidence("EXPLICIT_SHADOW_SNAPSHOT", true, "", profit, used);
        } catch (bytes memory reason) {
            require(IRhToken(RhAddresses.USDG).balanceOf(PAPER_OWNER) == beforeOwner, "FAILURE_OWNER_CASH");
            _requireEmptyExecutor(executor);
            emit ForkEvidence("EXPLICIT_SHADOW_SNAPSHOT", false, reason, 0, beforeGas - gasleft());
        }
    }
}
