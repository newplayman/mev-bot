// SPDX-License-Identifier: MIT
pragma solidity 0.8.26;

import "../src/LiqWsNet.sol";

interface Vm {
    function etch(address target, bytes calldata code) external;
    function store(address target, bytes32 slot, bytes32 value) external;
    function prank(address sender) external;
    function expectRevert(bytes4 selector) external;
}

contract MockToken {
    mapping(address => uint256) public balances;
    mapping(address => mapping(address => uint256)) public allowances;
    address private constant V2_PAIR = 0x59F95461E68e0c77605299791E1449f175165B54;

    function balanceOf(address account) external view returns (uint256) { return balances[account]; }
    function mint(address to, uint256 amount) external { balances[to] += amount; }
    function approve(address spender, uint256 amount) external returns (bool) {
        allowances[msg.sender][spender] = amount;
        return true;
    }
    function transfer(address to, uint256 amount) external returns (bool) {
        require(balances[msg.sender] >= amount, "balance");
        balances[msg.sender] -= amount;
        uint256 fee = to == V2_PAIR ? amount / 20 : 0;
        balances[to] += amount - fee;
        return true;
    }
    function transferFrom(address from, address to, uint256 amount) external returns (bool) {
        require(allowances[from][msg.sender] >= amount, "allowance");
        require(balances[from] >= amount, "balance");
        allowances[from][msg.sender] -= amount;
        balances[from] -= amount;
        balances[to] += amount;
        return true;
    }
}

contract MockWrappedNet {
    address private constant SNET = 0xb773ec2C326B7f98a5a83fc098825492F020a4c7;
    function balanceOf(address account) external view returns (uint256) { return balances[account]; }
    function mint(address to, uint256 amount) external { balances[to] += amount; }
    function transfer(address to, uint256 amount) external returns (bool) {
        require(balances[msg.sender] >= amount, "balance");
        balances[msg.sender] -= amount;
        balances[to] += amount;
        return true;
    }
    function approve(address spender, uint256 amount) external returns (bool) {
        allowances[msg.sender][spender] = amount;
        return true;
    }
    function unwrap(uint256 amount) external returns (uint256) {
        MockToken(SNET).mint(msg.sender, amount * 4);
        return amount * 4;
    }
    mapping(address => uint256) public balances;
    mapping(address => mapping(address => uint256)) public allowances;
}

interface IMockCallback { function onMorphoLiquidate(uint256 repaidAssets, bytes calldata data) external; }
interface IMockUnlock { function unlockCallback(bytes calldata data) external returns (bytes memory); }
interface IMockToken { function mint(address to, uint256 amount) external; function transferFrom(address from, address to, uint256 amount) external returns (bool); function transfer(address to, uint256 amount) external returns (bool); }

contract MockStaking {
    address private constant NET = 0xCA9c78Dd337A67F6e0077F65F5E9218719d30eDf;
    function unstake(address recipient, uint256 amount) external returns (uint256) {
        IMockToken(NET).mint(recipient, amount);
        return amount;
    }
}

contract MockPoolManager {
    address private constant USDG = 0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168;
    uint256 private lastAmount;
    function unlock(bytes calldata data) external returns (bytes memory) { return IMockUnlock(msg.sender).unlockCallback(data); }
    function swap(WsNetPoolKey memory, WsNetSwapParams memory params, bytes calldata) external returns (int256) {
        uint256 specified = uint256(-params.amountSpecified);
        lastAmount = specified * 60 / 100;
        uint256 output = lastAmount * 2;
        return (int256(output) << 128) | int256(uint256(uint128(-int128(int256(lastAmount)))));
    }
    function sync(address) external {}
    function settle() external payable returns (uint256) { return lastAmount; }
    function take(address currency, address to, uint256 amount) external {
        require(currency == USDG, "currency");
        IMockToken(USDG).mint(to, amount);
    }
}

contract MockV2Pair {
    address private constant USDG = 0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168;
    address private constant NET = 0xCA9c78Dd337A67F6e0077F65F5E9218719d30eDf;
    function token0() external pure returns (address) { return USDG; }
    function token1() external pure returns (address) { return NET; }
    function getReserves() external pure returns (uint112, uint112, uint32) { return (1_000_000, 1_000_000, 0); }
    function swap(uint256 amount0Out, uint256, address to, bytes calldata) external {
        require(IMockToken(USDG).transfer(to, amount0Out), "output transfer");
    }
}

contract MockOracle {
    bool public shouldRevert;
    uint256 public configuredPrice;

    function price() external view returns (uint256) {
        require(!shouldRevert, "mock oracle revert");
        return configuredPrice;
    }
}

contract MockMorpho {
    uint256 public successfulCalls;
    bool public callbackEnabled;
    IMorphoWsNet.Market private configuredMarket;
    mapping(address => IMorphoWsNet.Position) private configuredPositions;
    bool public hasConfiguredMarket;
    address private constant WSNET = 0x63C12667638f2Ae6fC6ae09B43D98Ec84a8586eA;
    address private constant USDG = 0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168;

    function market(bytes32) external view returns (IMorphoWsNet.Market memory) {
        if (hasConfiguredMarket) return configuredMarket;
        return IMorphoWsNet.Market({
            totalSupplyAssets: 1e18,
            totalSupplyShares: 1e18,
            totalBorrowAssets: 1e18,
            totalBorrowShares: 1e18,
            lastUpdate: uint128(block.timestamp == 0 ? 0 : block.timestamp - 1),
            fee: 0
        });
    }

    function position(bytes32, address borrower) external view returns (IMorphoWsNet.Position memory) {
        require(borrower != address(0xdead), "mock health revert");
        IMorphoWsNet.Position memory configured = configuredPositions[borrower];
        if (configured.borrowShares != 0 || configured.collateral != 0) return configured;
        uint128 shares = borrower == address(0xcafe) ? uint128(500e15) : uint128(800e15);
        return IMorphoWsNet.Position({supplyShares: 0, borrowShares: shares, collateral: uint128(800e15)});
    }

    function configureMarket(IMorphoWsNet.Market calldata value) external {
        configuredMarket = value;
        hasConfiguredMarket = true;
    }

    function configurePosition(address borrower, IMorphoWsNet.Position calldata value) external {
        configuredPositions[borrower] = value;
    }

    function liquidate(
        IMorphoWsNet.MarketParams calldata,
        address borrower,
        uint256,
        uint256,
        bytes calldata data
    ) external returns (uint256 seizedAssetsOut, uint256 repaidAssets) {
        require(borrower != address(0xbeef), "mock candidate revert");
        if (callbackEnabled) {
            seizedAssetsOut = 100;
            repaidAssets = 1;
            IMockToken(WSNET).mint(msg.sender, seizedAssetsOut);
            IMockCallback(msg.sender).onMorphoLiquidate(repaidAssets, data);
            require(IMockToken(USDG).transferFrom(msg.sender, address(this), repaidAssets), "repay");
        } else {
            seizedAssetsOut = 1;
            repaidAssets = 1;
        }
        successfulCalls++;
    }
}

contract MockAdaptiveCurve {
    uint256 public configuredRate;

    function borrowRateView(IMorphoWsNet.MarketParams calldata, IMorphoWsNet.Market calldata)
        external
        view
        returns (uint256)
    {
        return configuredRate;
    }
}

contract LiqWsNetTest {
    Vm private constant vm = Vm(address(uint160(uint256(keccak256("hevm cheat code")))));
    address private constant OWNER = address(uint160(0xa11ce));
    address private constant MORPHO = 0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010;
    address private constant ORACLE = 0xCDE9599059f8Ae6D6B9F33A0aF7877827ec75F16;
    address private constant USDG = 0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168;
    address private constant WSNET = 0x63C12667638f2Ae6fC6ae09B43D98Ec84a8586eA;
    address private constant NET = 0xCA9c78Dd337A67F6e0077F65F5E9218719d30eDf;
    address private constant IRM = 0x2BD3d5965B26B51814AC95127B2b80dD6CcC0fa1;
    address private constant SNET = 0xb773ec2C326B7f98a5a83fc098825492F020a4c7;
    address private constant STAKING = 0xB078cc304A0B264C5F3680DC0488954ACcd02E87;
    address private constant V2_PAIR = 0x59F95461E68e0c77605299791E1449f175165B54;
    address private constant POOL_MANAGER = 0x8366a39CC670B4001A1121B8F6A443A643e40951;

    LiqWsNet private liq;
    MockMorpho private morphoCode;
    MockOracle private oracleCode;
    MockAdaptiveCurve private irmCode;

    function setUp() public {
        address[] memory initialExecutors = new address[](1);
        initialExecutors[0] = address(this);
        liq = new LiqWsNet(OWNER, initialExecutors);
        morphoCode = new MockMorpho();
        oracleCode = new MockOracle();
        irmCode = new MockAdaptiveCurve();
        MockToken tokenCode = new MockToken();
        MockWrappedNet wrappedCode = new MockWrappedNet();
        MockStaking stakingCode = new MockStaking();
        MockV2Pair pairCode = new MockV2Pair();
        MockPoolManager poolCode = new MockPoolManager();
        vm.etch(MORPHO, address(morphoCode).code);
        vm.etch(ORACLE, address(oracleCode).code);
        vm.etch(IRM, address(irmCode).code);
        vm.etch(USDG, address(tokenCode).code);
        vm.etch(WSNET, address(wrappedCode).code);
        vm.etch(SNET, address(tokenCode).code);
        vm.etch(STAKING, address(stakingCode).code);
        vm.etch(V2_PAIR, address(pairCode).code);
        vm.etch(POOL_MANAGER, address(poolCode).code);
        vm.etch(NET, address(tokenCode).code);
        vm.store(ORACLE, bytes32(uint256(1)), bytes32(uint256(1e36)));
    }

    function testHealthyCandidateExitsBeforeMorphoLiquidate() public {
        LiqWsNet.Request[] memory requests = _oneRequest(address(0xcafe));
        liq.liquidate(requests);
        require(MockMorpho(MORPHO).successfulCalls() == 0, "healthy candidate reached liquidation");
    }

    function testAccruedInterestCanFlipHealthWithUnchangedBorrowShares() public {
        LiqWsNet.Request[] memory requests = _oneRequest(address(0xcafe));
        liq.liquidate(requests);
        require(MockMorpho(MORPHO).successfulCalls() == 0, "zero-interest position should be healthy");

        vm.store(IRM, bytes32(uint256(0)), bytes32(uint256(300_000_000_000_000_000)));
        liq.liquidate(requests);
        require(MockMorpho(MORPHO).successfulCalls() == 1, "accrued interest should flip health");
    }

    function testMorphoVirtualSharesAndRoundUpSetHealthBoundary() public {
        MockMorpho(MORPHO).configureMarket(IMorphoWsNet.Market({
            totalSupplyAssets: 1_100_000,
            totalSupplyShares: 1_000_000,
            totalBorrowAssets: 1_100_000,
            totalBorrowShares: 1,
            lastUpdate: uint128(block.timestamp),
            fee: 0
        }));
        MockMorpho(MORPHO).configurePosition(address(0xcafe), IMorphoWsNet.Position({
            supplyShares: 0,
            borrowShares: 1,
            collateral: 2
        }));
        LiqWsNet.Request[] memory requests = _oneRequest(address(0xcafe));
        liq.liquidate(requests);
        require(MockMorpho(MORPHO).successfulCalls() == 1, "Morpho virtual-share round-up boundary was treated healthy");
    }

    function testOracleRevertExitsBeforeMorphoHealthOrLiquidate() public {
        vm.store(ORACLE, bytes32(uint256(0)), bytes32(uint256(1)));
        LiqWsNet.Request[] memory requests = _oneRequest(address(0x1234));
        liq.liquidate(requests);
        require(MockMorpho(MORPHO).successfulCalls() == 0, "oracle revert reached liquidation");
    }

    function testCallbackSplitsV4AndTaxedV2AndRepaysMorpho() public {
        vm.store(MORPHO, bytes32(uint256(1)), bytes32(uint256(1)));
        MockToken(NET).mint(V2_PAIR, 1_000_000);
        MockToken(USDG).mint(V2_PAIR, 1_000_000);
        LiqWsNet.Request[] memory requests = _oneRequest(address(0x1234));
        requests[0].seizedAssets = 0;
        requests[0].repaidShares = 1;
        requests[0].minProfitUSDG = 20;
        liq.liquidate(requests);
        require(MockMorpho(MORPHO).successfulCalls() == 1, "callback liquidation did not settle");
        require(MockToken(USDG).balanceOf(address(liq)) == 534, "net USDG after repayment mismatch");
        require(MockToken(NET).balanceOf(V2_PAIR) - 1_000_000 == 240, "5% taxed V2 input mismatch");
    }

    function testCallbackRevertsBelowProfitFloorWithoutKeepingSeizedAssets() public {
        vm.store(MORPHO, bytes32(uint256(1)), bytes32(uint256(1)));
        MockToken(NET).mint(V2_PAIR, 1_000_000);
        MockToken(USDG).mint(V2_PAIR, 1_000_000);
        LiqWsNet.Request[] memory requests = _oneRequest(address(0x1234));
        requests[0].seizedAssets = 0;
        requests[0].repaidShares = 1;
        requests[0].minProfitUSDG = 10_000;
        liq.liquidate(requests);
        require(MockMorpho(MORPHO).successfulCalls() == 0, "below-floor callback was accepted");
        require(MockToken(WSNET).balanceOf(address(liq)) == 0, "reverted candidate kept collateral");
        require(MockToken(USDG).balanceOf(address(liq)) == 0, "reverted candidate kept proceeds");
    }

    function testUnauthorizedCallbackReverts() public {
        vm.expectRevert(LiqWsNet.CallbackNotExpected.selector);
        liq.onMorphoLiquidate(1, bytes(""));
    }

    function testOneCandidateFailureDoesNotStopLaterCandidate() public {
        LiqWsNet.Request[] memory requests = new LiqWsNet.Request[](2);
        requests[0] = _request(address(0xbeef));
        requests[1] = _request(address(0x1234));
        liq.liquidate(requests);
        require(MockMorpho(MORPHO).successfulCalls() == 1, "later candidate was not isolated");
    }

    function testNonExecutorCannotLiquidate() public {
        vm.prank(address(0xbad));
        vm.expectRevert(LiqWsNet.Unauthorized.selector);
        liq.liquidate(new LiqWsNet.Request[](0));
    }

    function testExecutorCannotSweepSetExecutorOrTransferOwnership() public {
        vm.expectRevert(LiqWsNet.Unauthorized.selector);
        liq.sweep(USDG);
        vm.expectRevert(LiqWsNet.Unauthorized.selector);
        liq.setExecutor(address(0xbad), true);
        vm.expectRevert(LiqWsNet.Unauthorized.selector);
        liq.transferOwnership(address(0xbad));
    }

    function testOwnerCanManageExecutorsAndTransferOwnership() public {
        vm.prank(OWNER);
        liq.setExecutor(address(0xE1), true);
        require(liq.executors(address(0xE1)), "owner could not add executor");
        require(liq.executorCount() == 2, "executor count mismatch");
        vm.prank(OWNER);
        liq.setExecutor(address(0xE1), false);
        require(!liq.executors(address(0xE1)), "owner could not remove executor");
        vm.prank(OWNER);
        liq.setExecutor(address(this), false);
        require(liq.executorCount() == 0, "owner could not revoke last executor");
        vm.expectRevert(LiqWsNet.Unauthorized.selector);
        liq.liquidate(new LiqWsNet.Request[](0));
        vm.prank(OWNER);
        liq.transferOwnership(address(0xb0b));
        require(liq.owner() == address(0xb0b), "ownership transfer failed");
    }

    function testOwnerSweepTransfersOnlyToCurrentOwner() public {
        MockToken(USDG).mint(address(liq), 55);
        vm.prank(OWNER);
        liq.sweep(USDG);
        require(MockToken(USDG).balanceOf(OWNER) == 55, "sweep destination mismatch");
        require(MockToken(USDG).balanceOf(address(liq)) == 0, "sweep retained tokens");
    }

    function _oneRequest(address borrower) private pure returns (LiqWsNet.Request[] memory requests) {
        requests = new LiqWsNet.Request[](1);
        requests[0] = _request(borrower);
    }

    function _request(address borrower) private pure returns (LiqWsNet.Request memory request) {
        request.marketParams = IMorphoWsNet.MarketParams({
            loanToken: 0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168,
            collateralToken: 0x63C12667638f2Ae6fC6ae09B43D98Ec84a8586eA,
            oracle: 0xCDE9599059f8Ae6D6B9F33A0aF7877827ec75F16,
            irm: 0x2BD3d5965B26B51814AC95127B2b80dD6CcC0fa1,
            lltv: 625_000_000_000_000_000
        });
        request.borrower = borrower;
        request.seizedAssets = 1;
        request.minProfitUSDG = 1;
    }
}
