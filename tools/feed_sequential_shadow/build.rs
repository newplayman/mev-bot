use std::path::PathBuf;

fn main() {
    let manifest = PathBuf::from(std::env::var_os("CARGO_MANIFEST_DIR").expect("manifest dir"));
    let brotli = manifest.join("vendor/brotli/c");
    let files = [
        "common/constants.c",
        "common/context.c",
        "common/dictionary.c",
        "common/platform.c",
        "common/shared_dictionary.c",
        "common/transform.c",
        "dec/bit_reader.c",
        "dec/decode.c",
        "dec/huffman.c",
        "dec/state.c",
        "enc/backward_references.c",
        "enc/backward_references_hq.c",
        "enc/bit_cost.c",
        "enc/block_splitter.c",
        "enc/brotli_bit_stream.c",
        "enc/cluster.c",
        "enc/command.c",
        "enc/compound_dictionary.c",
        "enc/compress_fragment.c",
        "enc/compress_fragment_two_pass.c",
        "enc/dictionary_hash.c",
        "enc/encode.c",
        "enc/encoder_dict.c",
        "enc/entropy_encode.c",
        "enc/fast_log.c",
        "enc/histogram.c",
        "enc/literal_cost.c",
        "enc/memory.c",
        "enc/metablock.c",
        "enc/static_dict.c",
        "enc/utf8_util.c",
    ];

    let mut build = cc::Build::new();
    build
        .include(brotli.join("include"))
        .include(brotli.join("common"))
        .include(brotli.join("dec"))
        .include(brotli.join("enc"))
        .file(manifest.join("src/nitro_brotli_shim.c"))
        .define("BROTLI_BUILD_ENC_EXTRA_API", None)
        .define("BROTLI_HAVE_LOG2", "1")
        .warnings(false);
    for file in files {
        build.file(brotli.join(file));
    }
    build.compile("nitro_brotli_pinned");

    println!("cargo:rerun-if-changed={}", brotli.display());
    println!("cargo:rerun-if-changed=src/nitro_brotli_shim.c");
}
