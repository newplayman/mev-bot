use rh_ctl::journal::{JournalOptions, PresendJournal};
use rh_ctl::types::OrderSent;
use std::alloc::{GlobalAlloc, Layout, System};
use std::os::unix::fs::PermissionsExt;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};

static COUNTING_ACTIVE: AtomicBool = AtomicBool::new(false);
static ALLOC_COUNT: AtomicUsize = AtomicUsize::new(0);

struct CountingAlloc;

unsafe impl GlobalAlloc for CountingAlloc {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        if COUNTING_ACTIVE.load(Ordering::SeqCst) {
            ALLOC_COUNT.fetch_add(1, Ordering::SeqCst);
        }
        unsafe { System.alloc(layout) }
    }

    unsafe fn dealloc(&self, ptr: *mut u8, layout: Layout) {
        unsafe { System.dealloc(ptr, layout) }
    }
}

#[global_allocator]
static GLOBAL: CountingAlloc = CountingAlloc;

#[test]
fn test_append_intent_zero_heap_allocation() {
    let temp_dir = tempfile::tempdir().expect("tempdir");
    let secure_dir = temp_dir.path().join("state");
    std::fs::create_dir_all(&secure_dir).expect("create secure_dir");
    std::fs::set_permissions(&secure_dir, std::fs::Permissions::from_mode(0o700))
        .expect("set 0700");

    let journal_path = secure_dir.join("presend_intent.bin");

    // Open journal with 1 MiB prezeroed capacity and background extender disabled to isolate hot path
    let options = JournalOptions {
        capacity: 1024 * 1024,
        use_odsync: false,
        enable_bg_extender: false,
        low_water_mark_slots: 10,
    };
    let journal = PresendJournal::open_with_options(&journal_path, options).expect("open journal");

    let order = OrderSent {
        msg_type: "order_sent".to_string(),
        seq: 1,
        ts_ms: 1728189600000,
        order_id: "ord_zero_alloc_01".to_string(),
        lease_id: "lease_benchmark_test".to_string(),
        nonce: 42,
        tx_hash: "0x1234567890abcdef1234567890abcdef1234567890abcdef1234567890abcdef".to_string(),
        worst_case_wei: 50_000_000_000,
        quote_block: 80507000,
        head_block_at_send: 80507000,
        journal_seq: 1,
        t_int_ns: 123456789,
        classification: None,
    };

    // Warm-up iteration before counting
    journal.append_intent(&order).expect("warmup append_intent");

    // Reset allocation counter and activate counting
    ALLOC_COUNT.store(0, Ordering::SeqCst);
    COUNTING_ACTIVE.store(true, Ordering::SeqCst);

    // CRITICAL HOT-PATH MEASUREMENT
    let res = journal.append_intent(&order);

    COUNTING_ACTIVE.store(false, Ordering::SeqCst);
    let total_allocations = ALLOC_COUNT.load(Ordering::SeqCst);

    assert!(res.is_ok(), "append_intent should succeed: {:?}", res.err());
    assert_eq!(
        total_allocations, 0,
        "ANTI-FABRICATION: append_intent must execute with EXACTLY 0 heap allocations! Measured: {}",
        total_allocations
    );
}
