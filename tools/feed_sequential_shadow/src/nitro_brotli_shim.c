#include <stddef.h>
#include <stdint.h>

#include "brotli/encode.h"

int nitro_pinned_brotli_compress(
    const uint8_t *input,
    size_t input_len,
    uint32_t quality,
    uint8_t *output,
    size_t *output_len) {
  if (output_len == NULL || (input_len > 0 && input == NULL) || output == NULL) {
    return 0;
  }

  BrotliEncoderState *state = BrotliEncoderCreateInstance(NULL, NULL, NULL);
  if (state == NULL) {
    return 0;
  }
  int ok = BrotliEncoderSetParameter(state, BROTLI_PARAM_QUALITY, quality) &&
           BrotliEncoderSetParameter(state, BROTLI_PARAM_LGWIN, BROTLI_DEFAULT_WINDOW);
  if (!ok) {
    BrotliEncoderDestroyInstance(state);
    return 0;
  }

  size_t available_in = input_len;
  const uint8_t *next_in = input;
  size_t available_out = *output_len;
  uint8_t *next_out = output;
  size_t total_out = 0;
  ok = BrotliEncoderCompressStream(
      state,
      BROTLI_OPERATION_FINISH,
      &available_in,
      &next_in,
      &available_out,
      &next_out,
      &total_out);
  if (!ok || available_in != 0 || !BrotliEncoderIsFinished(state)) {
    BrotliEncoderDestroyInstance(state);
    return 0;
  }
  *output_len = total_out;
  BrotliEncoderDestroyInstance(state);
  return 1;
}
