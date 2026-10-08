use rh_quote::{prepared_ticks::{with_arrays,with_frame},tick_window::SharedTicks};
use std::collections::BTreeMap;
fn source(n:i128)->SharedTicks {BTreeMap::from([(1,n)]).into()}
#[test]
fn independent_nested_panic_restores_outer_and_thread_isolation() {
 let ticks=source(7);
 let (_,s)=with_frame(true,|| {
  with_arrays(&ticks,|_,n|assert_eq!(n,&[7]));
  let failed=std::panic::catch_unwind(||with_frame(true,||{with_arrays(&ticks,|_,_|());panic!("nested review unwind")}));
  assert!(failed.is_err());with_arrays(&ticks,|_,n|assert_eq!(n,&[7]));
  let cloned=ticks.clone();let (_,child)=std::thread::spawn(move||with_frame(true,||with_arrays(&cloned,|_,n|assert_eq!(n,&[7])))).join().unwrap();
  assert_eq!(child.hits,0);assert_eq!(child.builds,1);
 });assert_eq!(s.builds,1);assert_eq!(s.hits,1);
}
#[test]
fn independent_actual_entry_limit_and_strong_hold_aba() {
 let (_,s)=with_frame(true,||for i in 0..4097 {let ticks=source(i);with_arrays(&ticks,|_,n|assert_eq!(n,&[i]));});
 assert_eq!(s.calls,4097);assert_eq!(s.entries,4096);assert_eq!(s.hits,0);assert_eq!(s.builds,4096);assert_eq!(s.fallback_budget,1);
}
#[test]
fn independent_actual_byte_accumulation_limit() {
 let (_,s)=with_frame(true,||for i in 0..52 {let ticks:SharedTicks=(0..16384).map(|t|(t,i)).collect();with_arrays(&ticks,|a,n|{assert_eq!(a.len(),16384);assert_eq!(n[0],i);assert_eq!(n[16383],i);});});
 assert_eq!(s.entries,51);assert_eq!(s.builds,51);assert_eq!(s.bytes,51*16384*20);assert_eq!(s.fallback_budget,1);assert_eq!(s.hits,0);
}
