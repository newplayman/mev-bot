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

interface IUniswapV2Pair {
    function token0() external view returns (address);
    function token1() external view returns (address);
    function getReserves() external view returns (uint112 reserve0, uint112 reserve1, uint32 blockTimestampLast);
}

contract UniversalV3Quoter {
    uint8 public constant MODEL_UNSUPPORTED = 0;
    uint8 public constant MODEL_V3_EXACT = 1;
    uint8 public constant MODEL_V2_ADAPTER_VERIFIED_FEE = 2;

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
    ) public returns (uint256 amountOut, int256 amount0, int256 amount1, uint8 modelFamily) {
        address t0;
        address t1;
        try IUniswapV3Pool(pool).token0() returns (address _t0) {
            t0 = _t0;
        } catch (bytes memory reason) {
            assembly {
                revert(add(reason, 32), mload(reason))
            }
        }
        try IUniswapV3Pool(pool).token1() returns (address _t1) {
            t1 = _t1;
        } catch (bytes memory reason) {
            assembly {
                revert(add(reason, 32), mload(reason))
            }
        }

        require(tokenIn == t0 || tokenIn == t1, "TOKEN_NOT_IN_POOL");
        bool zeroForOne = (tokenIn == t0);

        try this.quote(pool, zeroForOne, int256(amountIn), sqrtPriceLimitX96) returns (uint256 outV3, int256 a0, int256 a1) {
            return (outV3, a0, a1, MODEL_V3_EXACT);
        } catch (bytes memory reason) {
            assembly {
                revert(add(reason, 32), mload(reason))
            }
        }
    }

    function _verifyV2TokenDirection(address pool, address tokenIn) internal view returns (bool zeroForOne) {
        address t0;
        address t1;
        try IUniswapV2Pair(pool).token0() returns (address _t0) {
            t0 = _t0;
        } catch (bytes memory reason) {
            assembly {
                revert(add(reason, 32), mload(reason))
            }
        }
        try IUniswapV2Pair(pool).token1() returns (address _t1) {
            t1 = _t1;
        } catch (bytes memory reason) {
            assembly {
                revert(add(reason, 32), mload(reason))
            }
        }
        require(tokenIn == t0 || tokenIn == t1, "TOKEN_NOT_IN_POOL");
        return (tokenIn == t0);
    }

    function _computeV2Out(
        address pool,
        bool zeroForOne,
        uint256 amountIn,
        uint24 feeBps
    ) internal view returns (uint256 amountOut) {
        (bool okRes, bytes memory dRes) = pool.staticcall(abi.encodeWithSelector(IUniswapV2Pair.getReserves.selector));
        require(okRes && dRes.length >= 64, "V2_RESERVES_FAILED");
        (uint112 r0, uint112 r1) = abi.decode(dRes, (uint112, uint112));

        uint256 reserveIn = zeroForOne ? uint256(r0) : uint256(r1);
        uint256 reserveOut = zeroForOne ? uint256(r1) : uint256(r0);
        require(reserveIn > 0 && reserveOut > 0 && amountIn > 0, "INSUFFICIENT_LIQUIDITY");

        uint256 amountInWithFee = amountIn * (10000 - uint256(feeBps));
        amountOut = (amountInWithFee * reserveOut) / ((reserveIn * 10000) + amountInWithFee);
    }

    function quoteV2WithVerifiedFee(
        address pool,
        address tokenIn,
        uint256 amountIn,
        uint24 feeBps
    ) public view returns (uint256 amountOut, int256 amount0, int256 amount1, uint8 modelFamily) {
        require(feeBps > 0 && feeBps < 10000, "INVALID_FEE");
        bool zeroForOne = _verifyV2TokenDirection(pool, tokenIn);
        amountOut = _computeV2Out(pool, zeroForOne, amountIn, feeBps);
        if (zeroForOne) {
            amount0 = int256(amountIn);
            amount1 = -int256(amountOut);
        } else {
            amount0 = -int256(amountOut);
            amount1 = int256(amountIn);
        }
        return (amountOut, amount0, amount1, MODEL_V2_ADAPTER_VERIFIED_FEE);
    }

    struct RoundtripResult {
        uint256 sizeUsdg;
        uint8 direction; // 1: A->B, 2: B->A
        uint256 leg1Out;
        uint256 leg2Out;
        int256 grossProfitUsdg; // quoteOut - amtInQuote (6 decimals)
        uint8 modelFamilyA;
        uint8 modelFamilyB;
    }

    function quoteRoundtripBest(
        address poolA,
        address poolB,
        address tokQuote,
        address tokBase,
        uint256[] calldata sizesUsdg
    ) external returns (RoundtripResult memory best) {
        best.grossProfitUsdg = -999999999999;
        best.modelFamilyA = MODEL_UNSUPPORTED;
        best.modelFamilyB = MODEL_UNSUPPORTED;

        for (uint256 i = 0; i < sizesUsdg.length; i++) {
            uint256 s = sizesUsdg[i];
            uint256 amtIn = s * 1e6;

            // Dir 1: Buy base on A, sell base on B
            try this.quoteExactInput(poolA, tokQuote, amtIn, 0) returns (uint256 outA, int256, int256, uint8 modelA) {
                if (outA > 0 && modelA == MODEL_V3_EXACT) {
                    try this.quoteExactInput(poolB, tokBase, outA, 0) returns (uint256 outB, int256, int256, uint8 modelB) {
                        if (outB > 0 && modelB == MODEL_V3_EXACT) {
                            int256 gp = int256(outB) - int256(amtIn);
                            if (gp > best.grossProfitUsdg) {
                                best.sizeUsdg = s;
                                best.direction = 1;
                                best.leg1Out = outA;
                                best.leg2Out = outB;
                                best.grossProfitUsdg = gp;
                                best.modelFamilyA = modelA;
                                best.modelFamilyB = modelB;
                            }
                        }
                    } catch {}
                }
            } catch {}

            // Dir 2: Buy base on B, sell base on A
            try this.quoteExactInput(poolB, tokQuote, amtIn, 0) returns (uint256 outB2, int256, int256, uint8 modelB2) {
                if (outB2 > 0 && modelB2 == MODEL_V3_EXACT) {
                    try this.quoteExactInput(poolA, tokBase, outB2, 0) returns (uint256 outA2, int256, int256, uint8 modelA2) {
                        if (outA2 > 0 && modelA2 == MODEL_V3_EXACT) {
                            int256 gp = int256(outA2) - int256(amtIn);
                            if (gp > best.grossProfitUsdg) {
                                best.sizeUsdg = s;
                                best.direction = 2;
                                best.leg1Out = outB2;
                                best.leg2Out = outA2;
                                best.grossProfitUsdg = gp;
                                best.modelFamilyA = modelB2;
                                best.modelFamilyB = modelA2;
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
        best.modelFamilyA = MODEL_UNSUPPORTED;
        best.modelFamilyB = MODEL_UNSUPPORTED;

        for (uint256 i = 0; i < amountsIn.length; i++) {
            uint256 amtIn = amountsIn[i];
            try this.quoteExactInput(poolA, tokQuote, amtIn, 0) returns (uint256 outA, int256, int256, uint8 modelA) {
                if (outA > 0 && modelA == MODEL_V3_EXACT) {
                    try this.quoteExactInput(poolB, tokBase, outA, 0) returns (uint256 outB, int256, int256, uint8 modelB) {
                        if (outB > 0 && modelB == MODEL_V3_EXACT) {
                            int256 gp = int256(outB) - int256(amtIn);
                            if (gp > best.grossProfitUsdg) {
                                best.sizeUsdg = amtIn;
                                best.direction = 1;
                                best.leg1Out = outA;
                                best.leg2Out = outB;
                                best.grossProfitUsdg = gp;
                                best.modelFamilyA = modelA;
                                best.modelFamilyB = modelB;
                            }
                        }
                    } catch {}
                }
            } catch {}
            try this.quoteExactInput(poolB, tokQuote, amtIn, 0) returns (uint256 outB2, int256, int256, uint8 modelB2) {
                if (outB2 > 0 && modelB2 == MODEL_V3_EXACT) {
                    try this.quoteExactInput(poolA, tokBase, outB2, 0) returns (uint256 outA2, int256, int256, uint8 modelA2) {
                        if (outA2 > 0 && modelA2 == MODEL_V3_EXACT) {
                            int256 gp = int256(outA2) - int256(amtIn);
                            if (gp > best.grossProfitUsdg) {
                                best.sizeUsdg = amtIn;
                                best.direction = 2;
                                best.leg1Out = outB2;
                                best.leg2Out = outA2;
                                best.grossProfitUsdg = gp;
                                best.modelFamilyA = modelB2;
                                best.modelFamilyB = modelA2;
                            }
                        }
                    } catch {}
                }
            } catch {}
        }
    }
}
