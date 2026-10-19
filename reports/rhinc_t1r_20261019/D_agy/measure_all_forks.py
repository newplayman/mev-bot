import subprocess, json, os, tempfile

def run_test(state_name, fork_arg, is_tx_hash, amounts):
    results = {}
    for amt in amounts:
        print(f"\n>>> Running {state_name} with borrowAmount = {amt} USDG...")
        
        sol_code = f"""// SPDX-License-Identifier: UNLICENSED
pragma solidity 0.8.26;

interface VmRh {{
    function createSelectFork(string calldata, bytes32) external returns (uint256);
    function createSelectFork(string calldata, uint256) external returns (uint256);
}}

interface IERC20 {{
    function balanceOf(address) external view returns (uint256);
    function transfer(address, uint256) external returns (bool);
    function approve(address, uint256) external returns (bool);
}}

interface IWwsNet {{
    function unwrap(uint256) external returns (uint256);
}}

interface IStaking {{
    function unstake(address, uint256) external returns (uint256);
}}

interface IUniswapV3Pool {{
    function swap(
        address recipient,
        bool zeroForOne,
        int256 amountSpecified,
        uint160 sqrtPriceLimitX96,
        bytes calldata data
    ) external returns (int256 amount0, int256 amount1);
}}

interface IUniswapV2Pair {{
    function getReserves() external view returns (uint112 reserve0, uint112 reserve1, uint32 blockTimestampLast);
    function swap(uint256 amount0Out, uint256 amount1Out, address to, bytes calldata data) external;
}}

interface IMorpho {{
    function flashLoan(address token, uint256 assets, bytes calldata data) external;
}}

contract ForkPipelineExecutor {{
    address public constant MORPHO = 0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010;
    address public constant USDG = 0x5fc5360D0400a0Fd4f2af552ADD042D716F1d168;
    address public constant WWSNET = 0x63C12667638f2Ae6fC6ae09B43D98Ec84a8586eA;
    address public constant WSNET = 0xb773ec2C326B7f98a5a83fc098825492F020a4c7;
    address public constant NET = 0xCA9c78Dd337A67F6e0077F65F5E9218719d30eDf;
    address public constant STAKING = 0xB078cc304A0B264C5F3680DC0488954ACcd02E87;
    address public constant POOL_V3 = 0x8315627976cab8bd937eB53D44D009e265D0e4DC;
    address public constant PAIR_V2 = 0x59F95461E68e0c77605299791E1449f175165B54;

    uint160 internal constant MIN_SQRT_RATIO = 4295128739;

    uint256 public wwsnetBought;
    uint256 public wsnetReceived;
    uint256 public netReceived;
    uint256 public usdgReturnedFromV2;
    int256 public netBalanceDeltaUsdg;
    bool public repaySucceeded;

    function execute(uint256 borrowAmount) external returns (uint256 profit) {{
        IMorpho(MORPHO).flashLoan(USDG, borrowAmount, abi.encode(borrowAmount));
        profit = IERC20(USDG).balanceOf(address(this));
    }}

    function onMorphoFlashLoan(uint256 assets, bytes calldata) external {{
        require(msg.sender == MORPHO, "caller not morpho");

        // 1. V3 swap
        IUniswapV3Pool(POOL_V3).swap(
            address(this),
            true,
            int256(assets),
            MIN_SQRT_RATIO + 1,
            abi.encode(assets)
        );

        // 2. unwrap WWSNET
        uint256 wwsBal = IERC20(WWSNET).balanceOf(address(this));
        wwsnetBought = wwsBal;
        IWwsNet(WWSNET).unwrap(wwsBal);

        // 3. unstake WSNET
        uint256 wsBal = IERC20(WSNET).balanceOf(address(this));
        wsnetReceived = wsBal;
        IERC20(WSNET).approve(STAKING, wsBal);
        IStaking(STAKING).unstake(address(this), wsBal);

        // 4. NET -> V2 swap
        uint256 netBal = IERC20(NET).balanceOf(address(this));
        netReceived = netBal;

        (uint112 reserve0, uint112 reserve1, ) = IUniswapV2Pair(PAIR_V2).getReserves();
        IERC20(NET).transfer(PAIR_V2, netBal);
        uint256 actualNetIn = IERC20(NET).balanceOf(PAIR_V2) - uint256(reserve1);

        uint256 amountInWithFee = actualNetIn * 997;
        uint256 amountOutUsdg = (amountInWithFee * uint256(reserve0)) / (uint256(reserve1) * 1000 + amountInWithFee);
        IUniswapV2Pair(PAIR_V2).swap(amountOutUsdg, 0, address(this), "");

        uint256 usdgBal = IERC20(USDG).balanceOf(address(this));
        usdgReturnedFromV2 = usdgBal;
        netBalanceDeltaUsdg = int256(usdgBal) - int256(assets);

        // 5. Repay flashLoan
        IERC20(USDG).approve(MORPHO, assets);
    }}

    function uniswapV3SwapCallback(
        int256 amount0Delta,
        int256 amount1Delta,
        bytes calldata
    ) external {{
        require(msg.sender == POOL_V3, "caller not pool");
        require(amount0Delta > 0, "invalid delta");
        IERC20(USDG).transfer(POOL_V3, uint256(amount0Delta));
    }}
}}

contract Runner {{
    VmRh internal constant vm = VmRh(address(uint160(uint256(keccak256("hevm cheat code")))));

    function test_run() public {{
        string memory rpc = "http://192.168.3.111:8547";
        {"vm.createSelectFork(rpc, bytes32(" + fork_arg + "));" if is_tx_hash else "vm.createSelectFork(rpc, uint256(" + str(fork_arg) + "));"}

        ForkPipelineExecutor exec = new ForkPipelineExecutor();
        exec.execute({amt} * 1e6);
    }}
}}
"""
        sol_file = f"test_exec_{amt}.sol"
        with open(sol_file, "w") as f:
            f.write(sol_code)
            
        tmp_out = tempfile.mkdtemp(prefix="f_out_")
        tmp_cache = tempfile.mkdtemp(prefix="f_cache_")
        
        cmd = [
            "forge", "test", "--contracts", sol_file,
            "--out", tmp_out, "--cache-path", tmp_cache,
            "-vvvv"
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        
        results[amt] = {
            "exit_code": res.returncode,
            "stdout": res.stdout,
            "stderr": res.stderr
        }
        print(f"Exit code for {amt} USDG: {res.returncode}")
        
    return results

def main():
    print("=== Running Complete Fork Pipeline Measurements ===")
    amounts = [1000, 2000, 4000]
    
    # State (a): Freeze block 92414432
    print("\n--- STATE (a): FREEZE BLOCK 92414432 ---")
    res_a = run_test("FreezeBlock_92414432", 92414432, False, amounts)
    
    # State (b): After dump tx in 89101399, before next touch tx 0xdb7e4393...
    print("\n--- STATE (b): DUMP BLOCK 89101399 BEFORE NEXT TOUCH TX ---")
    res_b = run_test("DumpBlock_89101399", "0xdb7e4393d6579711a0af929ecde8dc1b08cd177522a58e019e70743c620e6403", True, amounts)
    
    # Save raw outputs
    with open("reports/rhinc_t1r_20261019/D/fork_measurement_raw.json", "w") as f:
        json.dump({"state_a": res_a, "state_b": res_b}, f, indent=2)
        
    print("\nSaved raw measurement outputs to reports/rhinc_t1r_20261019/D/fork_measurement_raw.json")

if __name__ == "__main__":
    main()
