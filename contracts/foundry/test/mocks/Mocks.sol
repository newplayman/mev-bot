// SPDX-License-Identifier: MIT
pragma solidity ^0.8.26;

// TEST-ONLY MOCKS for ArbExecutorV1 contract-level tests. Never deployed anywhere; they only ever run
// inside the local Foundry EVM. Behavioural knobs deliberately let a "pool" misbehave (F1/F2 scenarios).

import {PoolKey, SwapParams} from "arb/ExecSimArbV4.sol";
import {ArbExecutorV1} from "arb/ArbExecutorV1.sol";

library TK {
    function send(address t, address to, uint256 a) internal {
        (bool s, bytes memory d) = t.call(abi.encodeWithSelector(0xa9059cbb, to, a));
        require(s && (d.length == 0 || abi.decode(d, (bool))), "MOCK_TRANSFER_FAILED");
    }

    function pull(address t, address from, address to, uint256 a) internal {
        (bool s, bytes memory d) = t.call(abi.encodeWithSelector(0x23b872dd, from, to, a));
        require(s && (d.length == 0 || abi.decode(d, (bool))), "MOCK_TRANSFERFROM_FAILED");
    }

    function bal(address t, address who) internal view returns (uint256) {
        if (t == address(0)) return who.balance;
        (bool s, bytes memory d) = t.staticcall(abi.encodeWithSelector(0x70a08231, who));
        require(s, "MOCK_BALANCEOF_FAILED");
        return abi.decode(d, (uint256));
    }
}

contract MockERC20 {
    uint8 public constant decimals = 18;
    uint256 public totalSupply;
    mapping(address => uint256) public balanceOf;
    mapping(address => mapping(address => uint256)) public allowance;

    /// USDT-style: transfer/approve return no data.
    bool public noReturn;
    /// transfer/approve return `false` without reverting and without moving funds.
    bool public retFalse;
    /// extra amount burned from the SENDER on every transfer (fee-on-send style token) - test knob
    uint256 public senderPenalty;

    function setPenalty(uint256 p) external {
        senderPenalty = p;
    }

    function setFlags(bool nr, bool rf) external {
        noReturn = nr;
        retFalse = rf;
    }

    function mint(address to, uint256 a) public {
        balanceOf[to] += a;
        totalSupply += a;
    }

    function _tail() internal view {
        if (noReturn) {
            assembly {
                return(0, 0)
            }
        }
    }

    function approve(address s, uint256 a) external returns (bool) {
        if (retFalse) return false;
        allowance[msg.sender][s] = a;
        _tail();
        return true;
    }

    function _mv(address f, address t, uint256 a) internal {
        require(balanceOf[f] >= a, "ERC20_BAL");
        balanceOf[f] -= a;
        balanceOf[t] += a;
    }

    function transfer(address to, uint256 a) external returns (bool) {
        if (retFalse) return false;
        _mv(msg.sender, to, a);
        if (senderPenalty > 0) {
            balanceOf[msg.sender] -= senderPenalty;
            totalSupply -= senderPenalty;
        }
        _tail();
        return true;
    }

    function transferFrom(address f, address t, uint256 a) external returns (bool) {
        if (retFalse) return false;
        uint256 al = allowance[f][msg.sender];
        require(al >= a, "ERC20_ALLOW");
        if (al != type(uint256).max) allowance[f][msg.sender] = al - a;
        _mv(f, t, a);
        _tail();
        return true;
    }
}

contract MockWETH is MockERC20 {
    function deposit() public payable {
        balanceOf[msg.sender] += msg.value;
        totalSupply += msg.value;
    }

    function withdraw(uint256 a) external {
        require(balanceOf[msg.sender] >= a, "WETH_BAL");
        balanceOf[msg.sender] -= a;
        totalSupply -= a;
        (bool ok, ) = msg.sender.call{value: a}("");
        require(ok, "WETH_ETH_SEND");
    }

    receive() external payable {
        deposit();
    }
}

contract MockArbSys {
    uint256 public n;

    function setBlock(uint256 b) external {
        n = b;
    }

    function arbBlockNumber() external view returns (uint256) {
        return n;
    }
}

interface IMorphoCb {
    function onMorphoFlashLoan(uint256 assets, bytes calldata data) external;
}

/// Mirrors Morpho Blue's flashLoan: transfer out, callback msg.sender, pull back via transferFrom.
contract MockMorpho {
    /// If non-zero, the callback is invoked with `assets + assetsSkew` (a lying Morpho).
    int256 public assetsSkew;
    uint256 public flashLoanCallCount;

    function setSkew(int256 s) external {
        assetsSkew = s;
    }

    function flashLoan(address token, uint256 assets, bytes calldata data) external {
        flashLoanCallCount++;
        TK.send(token, msg.sender, assets);
        uint256 cbAssets = uint256(int256(assets) + assetsSkew);
        IMorphoCb(msg.sender).onMorphoFlashLoan(cbAssets, data);
        TK.pull(token, msg.sender, address(this), assets);
    }

    /// Hypothetical "external callback targeting": Morpho calls `receiver` without any loan.
    function flashLoanTo(address receiver, uint256 assets, bytes calldata data) external {
        IMorphoCb(receiver).onMorphoFlashLoan(assets, data);
    }
}

contract CallbackAccomplice {
    function attack(address ex, bytes4 sel, int256 d0, int256 d1, bytes calldata data) external {
        (bool ok, bytes memory r) = ex.call(abi.encodeWithSelector(sel, d0, d1, data));
        if (!ok) {
            assembly {
                revert(add(r, 32), mload(r))
            }
        }
    }
}

/// A V3-style pool whose behaviour can be tuned from honest to malicious.
contract MockV3Pool {
    address public token0;
    address public token1;
    /// output per input in bps (10000 = 1:1) for token0->token1 and token1->token0
    uint256 public bps01 = 10000;
    uint256 public bps10 = 10000;

    // ---- behaviour knobs ----
    bytes4 public cbSel = 0xfa461e33; // uniswapV3SwapCallback(int256,int256,bytes)
    uint8 public calls = 1; // how many times the callback is invoked inside one swap()
    bool public swallow; // swallow callback reverts instead of bubbling them
    bool public enforcePay = true; // honest pools revert "IIA" when not paid
    bool public claimOverride;
    int256 public claim0;
    int256 public claim1;
    uint256 public outBps = 10000; // scales the honest output (stingy < 10000, generous > 10000)
    address public accomplice; // if set, callbacks are issued through this third-party contract
    bytes public rawCb; // if non-empty: raw calldata used instead of the encoded callback
    bool public attackAdmin; // try owner functions of the executor from inside the callback window

    bool[5] public attackOk;
    bytes[5] internal _attackRet;
    uint256 public swapCount;
    uint256 public lastAmountIn;
    uint256 public swallowedCount;

    constructor(address t0, address t1) {
        token0 = t0;
        token1 = t1;
    }

    // setters (public config)
    function setRates(uint256 a, uint256 b) external { bps01 = a; bps10 = b; }
    function setCbSel(bytes4 s) external { cbSel = s; }
    function setCalls(uint8 c) external { calls = c; }
    function setSwallow(bool s) external { swallow = s; }
    function setEnforcePay(bool e) external { enforcePay = e; }
    function setClaim(bool on, int256 a, int256 b) external { claimOverride = on; claim0 = a; claim1 = b; }
    function setOutBps(uint256 o) external { outBps = o; }
    function setAccomplice(address a) external { accomplice = a; }
    function setRawCb(bytes calldata r) external { rawCb = r; }
    function setAttackAdmin(bool a) external { attackAdmin = a; }
    function setTokens(address t0, address t1) external { token0 = t0; token1 = t1; }

    function attackRet(uint256 i) external view returns (bytes memory) { return _attackRet[i]; }

    /// Lets this pool become the executor's owner (to exercise owner re-entrancy from a pool).
    function acceptOn(address ex) external {
        ArbExecutorV1(payable(ex)).acceptOwnership();
    }

    function _attack(address ex, address tok) internal {
        ArbExecutorV1.ArbPlan memory p;
        bytes[5] memory c;
        c[0] = abi.encodeWithSignature("withdraw(address,uint256)", tok, type(uint256).max);
        c[1] = abi.encodeCall(ArbExecutorV1.executeArb, (p));
        c[2] = abi.encodeWithSignature("setPaused(bool)", true);
        c[3] = abi.encodeWithSignature("transferOwnership(address)", address(this));
        c[4] = abi.encodeWithSignature("acceptOwnership()");
        for (uint256 i; i < 5; i++) {
            (bool ok, bytes memory r) = ex.call(c[i]);
            attackOk[i] = ok;
            _attackRet[i] = r;
        }
    }

    function _doCallback(int256 d0, int256 d1, bytes memory data) internal {
        bool ok;
        bytes memory ret;
        if (accomplice != address(0)) {
            (ok, ret) = accomplice.call(
                abi.encodeWithSelector(CallbackAccomplice.attack.selector, msg.sender, cbSel, d0, d1, data)
            );
        } else if (rawCb.length > 0) {
            (ok, ret) = msg.sender.call(rawCb);
        } else {
            (ok, ret) = msg.sender.call(abi.encodeWithSelector(cbSel, d0, d1, data));
        }
        if (!ok) {
            if (swallow) {
                swallowedCount++;
                return;
            }
            assembly {
                revert(add(ret, 32), mload(ret))
            }
        }
    }

    function swap(
        address recipient,
        bool zeroForOne,
        int256 amountSpecified,
        uint160,
        bytes calldata data
    ) external returns (int256, int256) {
        swapCount++;
        uint256 amountIn = uint256(amountSpecified);
        lastAmountIn = amountIn;
        (address tIn, address tOut) = zeroForOne ? (token0, token1) : (token1, token0);
        uint256 out = (amountIn * (zeroForOne ? bps01 : bps10)) / 10000;
        out = (out * outBps) / 10000;

        if (attackAdmin) _attack(msg.sender, tOut);

        // V3 pays the output first, then asks for the input via the callback.
        if (out > 0) TK.send(tOut, recipient, out);

        int256 d0;
        int256 d1;
        if (claimOverride) {
            d0 = claim0;
            d1 = claim1;
        } else {
            d0 = zeroForOne ? int256(amountIn) : -int256(out);
            d1 = zeroForOne ? -int256(out) : int256(amountIn);
        }

        uint256 balBefore = TK.bal(tIn, address(this));
        for (uint8 i; i < calls; i++) {
            _doCallback(d0, d1, data);
        }
        if (enforcePay) {
            require(TK.bal(tIn, address(this)) >= balBefore + amountIn, "IIA");
        }
        return (d0, d1);
    }
}

/// Constant-product V2 pair with a real K check (fee in bps of 10000).
contract MockV2Pair {
    address public token0;
    address public token1;
    uint112 internal r0;
    uint112 internal r1;
    uint256 public feeBps = 30;
    uint256 public outBps = 10000; // < 10000 => pair under-delivers vs the requested amount
    bool public stealInput; // keep the input, deliver nothing

    constructor(address t0, address t1) {
        token0 = t0;
        token1 = t1;
    }

    function setFee(uint256 f) external { feeBps = f; }
    function setOutBps(uint256 o) external { outBps = o; }
    function setSteal(bool s) external { stealInput = s; }

    function sync() external {
        r0 = uint112(TK.bal(token0, address(this)));
        r1 = uint112(TK.bal(token1, address(this)));
    }

    function getReserves() external view returns (uint112, uint112, uint32) {
        return (r0, r1, 0);
    }

    function swap(uint256 a0o, uint256 a1o, address to, bytes calldata) external {
        require(a0o > 0 || a1o > 0, "INSUFFICIENT_OUTPUT");
        require(a0o < r0 && a1o < r1, "INSUFFICIENT_LIQUIDITY");
        if (stealInput) return;
        uint256 s0 = (a0o * outBps) / 10000;
        uint256 s1 = (a1o * outBps) / 10000;
        if (s0 > 0) TK.send(token0, to, s0);
        if (s1 > 0) TK.send(token1, to, s1);
        uint256 b0 = TK.bal(token0, address(this));
        uint256 b1 = TK.bal(token1, address(this));
        uint256 in0 = b0 > r0 - a0o ? b0 - (r0 - a0o) : 0;
        uint256 in1 = b1 > r1 - a1o ? b1 - (r1 - a1o) : 0;
        require(in0 > 0 || in1 > 0, "INSUFFICIENT_INPUT");
        require((b0 * 10000 - in0 * feeBps) * (b1 * 10000 - in1 * feeBps) >= uint256(r0) * uint256(r1) * 1e8, "K");
        r0 = uint112(b0);
        r1 = uint112(b1);
    }
}

interface IUnlockCb {
    function unlockCallback(bytes calldata data) external returns (bytes memory);
}

/// Uniswap-V4-like PoolManager with flash accounting: the unlocker must net every currency delta to
/// zero before `unlock` returns ("CurrencyNotSettled" otherwise), like the real PoolManager.
contract MockPoolManager {
    uint256 public bps01 = 10000;
    uint256 public bps10 = 10000;
    bool public overrideDeltas;
    int128 public ovr0;
    int128 public ovr1;

    address internal locker;
    bool internal unlocked;
    mapping(address => int256) public delta;
    address[] internal touched;
    address internal syncedCurrency;
    uint256 internal syncedBalance;
    uint256 public swapCount;

    function setRates(uint256 a, uint256 b) external { bps01 = a; bps10 = b; }
    function setOverride(bool on, int128 a, int128 b) external { overrideDeltas = on; ovr0 = a; ovr1 = b; }

    function _account(address c, int256 d) internal {
        touched.push(c);
        delta[c] += d;
    }

    function unlock(bytes calldata data) external returns (bytes memory r) {
        locker = msg.sender;
        unlocked = true;
        r = IUnlockCb(msg.sender).unlockCallback(data);
        unlocked = false;
        for (uint256 i; i < touched.length; i++) {
            require(delta[touched[i]] == 0, "CurrencyNotSettled");
        }
        delete touched;
    }

    function swap(PoolKey memory key, SwapParams memory p, bytes calldata) external returns (int256 d) {
        require(unlocked && msg.sender == locker, "ManagerLocked");
        swapCount++;
        int128 d0;
        int128 d1;
        if (overrideDeltas) {
            d0 = ovr0;
            d1 = ovr1;
        } else {
            require(p.amountSpecified < 0, "MOCK_EXACT_INPUT_ONLY");
            uint256 inAmt = uint256(-p.amountSpecified);
            uint256 outAmt = (inAmt * (p.zeroForOne ? bps01 : bps10)) / 10000;
            d0 = p.zeroForOne ? -int128(int256(inAmt)) : int128(int256(outAmt));
            d1 = p.zeroForOne ? int128(int256(outAmt)) : -int128(int256(inAmt));
        }
        _account(key.currency0, d0);
        _account(key.currency1, d1);
        assembly {
            d := or(shl(128, d0), and(sub(shl(128, 1), 1), d1))
        }
    }

    function sync(address currency) external {
        require(unlocked, "ManagerLocked");
        syncedCurrency = currency;
        syncedBalance = currency == address(0) ? 0 : TK.bal(currency, address(this));
    }

    function settle() external payable returns (uint256 paid) {
        require(unlocked, "ManagerLocked");
        address c = syncedCurrency;
        if (c == address(0)) {
            paid = msg.value;
            _account(address(0), int256(paid));
        } else {
            paid = TK.bal(c, address(this)) - syncedBalance;
            syncedCurrency = address(0);
            _account(c, int256(paid));
        }
    }

    function take(address currency, address to, uint256 amount) external {
        require(unlocked && msg.sender == locker, "ManagerLocked");
        _account(currency, -int256(amount));
        if (currency == address(0)) {
            (bool ok, ) = to.call{value: amount}("");
            require(ok, "MOCK_ETH_TAKE_FAILED");
        } else {
            TK.send(currency, to, amount);
        }
    }

    receive() external payable {}
}

/// Programmable owner: can refuse ETH, or re-enter `withdraw` from its receive hook.
contract ProgrammableOwner {
    bool public rejectEth;
    bool public reenter;
    address public target;
    bool public reenterOk;
    bytes public reenterRet;

    function configure(bool rej, bool re, address t) external {
        rejectEth = rej;
        reenter = re;
        target = t;
    }

    function exec(address t, bytes calldata d) external returns (bool ok, bytes memory ret) {
        (ok, ret) = t.call(d);
    }

    receive() external payable {
        require(!rejectEth, "NO_ETH");
        if (reenter) {
            (reenterOk, reenterRet) = target.call(abi.encodeWithSignature("withdraw(address,uint256)", address(0), 1));
        }
    }
}
