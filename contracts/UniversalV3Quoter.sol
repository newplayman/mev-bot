// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

interface IUniswapV3Pool {
    function token0() external view returns (address);
    function token1() external view returns (address);
    function swap(
        address recipient,
        bool zeroForOne,
        int256 amountSpecified,
        uint160 sqrtPriceLimitX96,
        bytes calldata data
    ) external returns (int256 amount0, int256 amount1);
}

contract UniversalV3Quoter {
    uint160 internal constant MIN_SQRT_RATIO = 4295128739 + 1;
    uint160 internal constant MAX_SQRT_RATIO = 1461446703485210103287273052203988822378723970342 - 1;

    function _revertDeltas(int256 amount0Delta, int256 amount1Delta) internal pure {
        assembly {
            let ptr := mload(0x40)
            mstore(ptr, amount0Delta)
            mstore(add(ptr, 0x20), amount1Delta)
            revert(ptr, 0x40)
        }
    }

    // Uniswap V3 swap callback
    function uniswapV3SwapCallback(int256 a0, int256 a1, bytes calldata) external pure {
        _revertDeltas(a0, a1);
    }

    // PancakeSwap V3 swap callback
    function pancakeV3SwapCallback(int256 a0, int256 a1, bytes calldata) external pure {
        _revertDeltas(a0, a1);
    }

    // Algebra / Ramses V3 Concentrated Liquidity swap callback
    function algebraSwapCallback(int256 a0, int256 a1, bytes calldata) external pure {
        _revertDeltas(a0, a1);
    }

    // Ramses swap callback variants
    function ramsesV3SwapCallback(int256 a0, int256 a1, bytes calldata) external pure {
        _revertDeltas(a0, a1);
    }

    function ramsesSwapCallback(int256 a0, int256 a1, bytes calldata) external pure {
        _revertDeltas(a0, a1);
    }

    function swapCallback(int256 a0, int256 a1, bytes calldata) external pure {
        _revertDeltas(a0, a1);
    }

    // Generic fallback callback handler
    fallback(bytes calldata data) external returns (bytes memory) {
        if (data.length >= 68) {
            int256 a0;
            int256 a1;
            assembly {
                a0 := calldataload(4)
                a1 := calldataload(36)
            }
            _revertDeltas(a0, a1);
        }
        revert("UNKNOWN_CALLBACK");
    }

    function quote(
        address pool,
        bool zeroForOne,
        int256 amountSpecified,
        uint160 sqrtPriceLimitX96
    ) public returns (uint256 amountOut, int256 amount0, int256 amount1) {
        if (sqrtPriceLimitX96 == 0) {
            sqrtPriceLimitX96 = zeroForOne ? MIN_SQRT_RATIO : MAX_SQRT_RATIO;
        }

        try IUniswapV3Pool(pool).swap(
            address(this),
            zeroForOne,
            amountSpecified,
            sqrtPriceLimitX96,
            ""
        ) {
            revert("SWAP_DID_NOT_REVERT");
        } catch (bytes memory reason) {
            if (reason.length == 64) {
                (amount0, amount1) = abi.decode(reason, (int256, int256));
                if (zeroForOne) {
                    require(amount1 < 0, "INVALID_OUTPUT_DELTA");
                    amountOut = uint256(-amount1);
                } else {
                    require(amount0 < 0, "INVALID_OUTPUT_DELTA");
                    amountOut = uint256(-amount0);
                }
                return (amountOut, amount0, amount1);
            }
            assembly {
                revert(add(reason, 32), mload(reason))
            }
        }
    }

    function quoteExactInput(
        address pool,
        address tokenIn,
        uint256 amountIn,
        uint160 sqrtPriceLimitX96
    ) public returns (uint256 amountOut, int256 amount0, int256 amount1) {
        address t0 = IUniswapV3Pool(pool).token0();
        bool zeroForOne = (tokenIn == t0);
        try this.quote(pool, zeroForOne, int256(amountIn), sqrtPriceLimitX96) returns (uint256 outV3, int256 a0, int256 a1) {
            return (outV3, a0, a1);
        } catch {
            (bool okRes, bytes memory dRes) = pool.staticcall(hex"0902f1ac");
            if (okRes && dRes.length >= 64) {
                (uint112 r0, uint112 r1) = abi.decode(dRes, (uint112, uint112));
                uint256 reserveIn = zeroForOne ? uint256(r0) : uint256(r1);
                uint256 reserveOut = zeroForOne ? uint256(r1) : uint256(r0);
                if (reserveIn > 0 && reserveOut > 0 && amountIn > 0) {
                    uint256 amountInWithFee = amountIn * 997;
                    uint256 numerator = amountInWithFee * reserveOut;
                    uint256 denominator = (reserveIn * 1000) + amountInWithFee;
                    amountOut = numerator / denominator;
                    if (zeroForOne) {
                        amount0 = int256(amountIn);
                        amount1 = -int256(amountOut);
                    } else {
                        amount0 = -int256(amountOut);
                        amount1 = int256(amountIn);
                    }
                    return (amountOut, amount0, amount1);
                }
            }
            revert("QUOTE_FAILED");
        }
    }

    struct RoundtripResult {
        uint256 sizeUsdg;
        uint8 direction; // 1: A->B, 2: B->A
        uint256 leg1Out;
        uint256 leg2Out;
        int256 grossProfitUsdg; // quoteOut - amtInQuote (6 decimals)
    }

    function quoteRoundtripBest(
        address poolA,
        address poolB,
        address tokQuote,
        address tokBase,
        uint256[] calldata sizesUsdg
    ) external returns (RoundtripResult memory best) {
        best.grossProfitUsdg = -999999999999;

        for (uint256 i = 0; i < sizesUsdg.length; i++) {
            uint256 s = sizesUsdg[i];
            uint256 amtIn = s * 1e6;

            // Dir 1: Buy base on A, sell base on B
            try this.quoteExactInput(poolA, tokQuote, amtIn, 0) returns (uint256 outA, int256, int256) {
                if (outA > 0) {
                    try this.quoteExactInput(poolB, tokBase, outA, 0) returns (uint256 outB, int256, int256) {
                        if (outB > 0) {
                            int256 gp = int256(outB) - int256(amtIn);
                            if (gp > best.grossProfitUsdg) {
                                best.sizeUsdg = s;
                                best.direction = 1;
                                best.leg1Out = outA;
                                best.leg2Out = outB;
                                best.grossProfitUsdg = gp;
                            }
                        }
                    } catch {}
                }
            } catch {}

            // Dir 2: Buy base on B, sell base on A
            try this.quoteExactInput(poolB, tokQuote, amtIn, 0) returns (uint256 outB2, int256, int256) {
                if (outB2 > 0) {
                    try this.quoteExactInput(poolA, tokBase, outB2, 0) returns (uint256 outA2, int256, int256) {
                        if (outA2 > 0) {
                            int256 gp = int256(outA2) - int256(amtIn);
                            if (gp > best.grossProfitUsdg) {
                                best.sizeUsdg = s;
                                best.direction = 2;
                                best.leg1Out = outB2;
                                best.leg2Out = outA2;
                                best.grossProfitUsdg = gp;
                            }
                        }
                    } catch {}
                }
            } catch {}
        }
    }

    function quoteRoundtripRaw(
        address poolA,
        address poolB,
        address tokQuote,
        address tokBase,
        uint256[] calldata amountsIn
    ) external returns (RoundtripResult memory best) {
        best.grossProfitUsdg = -999999999999999999;
        for (uint256 i = 0; i < amountsIn.length; i++) {
            uint256 amtIn = amountsIn[i];
            try this.quoteExactInput(poolA, tokQuote, amtIn, 0) returns (uint256 outA, int256, int256) {
                if (outA > 0) {
                    try this.quoteExactInput(poolB, tokBase, outA, 0) returns (uint256 outB, int256, int256) {
                        if (outB > 0) {
                            int256 gp = int256(outB) - int256(amtIn);
                            if (gp > best.grossProfitUsdg) {
                                best.sizeUsdg = amtIn;
                                best.direction = 1;
                                best.leg1Out = outA;
                                best.leg2Out = outB;
                                best.grossProfitUsdg = gp;
                            }
                        }
                    } catch {}
                }
            } catch {}
            try this.quoteExactInput(poolB, tokQuote, amtIn, 0) returns (uint256 outB2, int256, int256) {
                if (outB2 > 0) {
                    try this.quoteExactInput(poolA, tokBase, outB2, 0) returns (uint256 outA2, int256, int256) {
                        if (outA2 > 0) {
                            int256 gp = int256(outA2) - int256(amtIn);
                            if (gp > best.grossProfitUsdg) {
                                best.sizeUsdg = amtIn;
                                best.direction = 2;
                                best.leg1Out = outB2;
                                best.leg2Out = outA2;
                                best.grossProfitUsdg = gp;
                            }
                        }
                    } catch {}
                }
            } catch {}
        }
    }
}
