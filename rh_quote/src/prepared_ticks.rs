//! Frame-local immutable tick-array sharing. No quote results or budgets are cached.
use crate::tick_window::SharedTicks;
use std::{cell::{Cell,RefCell}, collections::HashMap, sync::Arc};
#[derive(Clone,Copy,Default,Debug,serde::Serialize)]
pub struct Stats {pub calls:u64,pub hits:u64,pub builds:u64,pub entries:usize,pub bytes:usize,pub fallback_budget:u64}
struct Prepared { _source:SharedTicks, ticks:Vec<i32>, nets:Vec<i128> }
struct Frame {share:bool, entries:HashMap<usize,Arc<Prepared>>,stats:Stats}
const MAX_BYTES:usize=16*1024*1024;
const MAX_ENTRIES:usize=4096;
thread_local! {static FRAME:RefCell<Option<Frame>>=const{RefCell::new(None)};static ENABLED:Cell<bool>=const{Cell::new(false)};}
pub fn set_sharing_enabled(enabled:bool){ENABLED.with(|e|e.set(enabled));}
pub fn sharing_enabled()->bool{ENABLED.with(Cell::get)}
/// Local rollback on unwind and nested frame: never lets an immutable allocation escape frame scope.
pub fn with_frame<R>(share:bool, evaluate:impl FnOnce()->R)->(R,Stats){
    struct Restore(Option<Frame>);
    impl Drop for Restore{fn drop(&mut self){FRAME.with(|f|*f.borrow_mut()=self.0.take());}}
    let previous=FRAME.with(|f|f.borrow_mut().replace(Frame{share,entries:HashMap::new(),stats:Stats::default()}));
    let restore=Restore(previous);let result=evaluate();let stats=FRAME.with(|f|f.borrow().as_ref().unwrap().stats);drop(restore);(result,stats)
}
pub fn with_arrays<R>(source:&SharedTicks, quote:impl FnOnce(&[i32],&[i128])->R)->R{
    let prepared=FRAME.with(|f|{
        let mut slot=f.borrow_mut();let Some(frame)=slot.as_mut()else{return None};frame.stats.calls+=1;
        if !frame.share{return None}
        let identity=source.as_ptr_identity();
        if let Some(hit)=frame.entries.get(&identity){frame.stats.hits+=1;return Some(Arc::clone(hit))}
        let bytes=source.len().saturating_mul(std::mem::size_of::<i32>()+std::mem::size_of::<i128>());
        if frame.entries.len()>=MAX_ENTRIES||frame.stats.bytes.saturating_add(bytes)>MAX_BYTES{frame.stats.fallback_budget+=1;return None}
        let prepared=Arc::new(Prepared{_source:source.clone(),ticks:source.keys().copied().collect(),nets:source.values().copied().collect()});
        frame.entries.insert(identity,Arc::clone(&prepared));frame.stats.builds+=1;frame.stats.entries=frame.entries.len();frame.stats.bytes+=bytes;Some(prepared)
    });
    if let Some(p)=prepared{return quote(&p.ticks,&p.nets)}
    let ticks:Vec<_>=source.keys().copied().collect();let nets:Vec<_>=source.values().copied().collect();quote(&ticks,&nets)
}
#[cfg(test)]mod tests{
 use super::*;use std::collections::BTreeMap;
 fn ticks()->SharedTicks{BTreeMap::from([(1,2),(3,-4)]).into()}
 #[test]fn sharing_is_exact_and_never_crosses_frame(){let source=ticks();let clone=source.clone();let (result,stats)=with_frame(true,||{with_arrays(&source,|a,b|assert_eq!((a,b),(&[1,3][..],&[2,-4][..])));with_arrays(&clone,|a,b|(a.to_vec(),b.to_vec()))});assert_eq!(result,(vec![1,3],vec![2,-4]));assert_eq!((stats.calls,stats.hits,stats.builds),(2,1,1));let (_,next)=with_frame(true,||with_arrays(&source,|_,_|()));assert_eq!(next.hits,0);assert_eq!(next.builds,1);}
 #[test]fn mutation_detaches_and_cannot_hit_old_contents(){let mut source=ticks();let(_,stats)=with_frame(true,||{with_arrays(&source,|_,_|());source.insert(3,77);with_arrays(&source,|_,nets|assert_eq!(nets,&[2,77]));});assert_eq!(stats.hits,0);assert_eq!(stats.builds,2);}
 #[test]fn baseline_and_budget_fallback_preserve_allowed_values(){let source=ticks();let (result,stats)=with_frame(false,||with_arrays(&source,|a,b|(a.to_vec(),b.to_vec())));assert_eq!(result,(vec![1,3],vec![2,-4]));assert_eq!(stats.hits,0);let (_,stats)=with_frame(true,||{FRAME.with(|f|f.borrow_mut().as_mut().unwrap().stats.bytes=MAX_BYTES);with_arrays(&source,|_,b|assert_eq!(b,&[2,-4]));});assert_eq!(stats.fallback_budget,1);}
 #[test]fn unwind_restores_inactive_cache(){let _=std::panic::catch_unwind(||with_frame(true,||panic!("test")));assert!(FRAME.with(|f|f.borrow().is_none()));}
}
