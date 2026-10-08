//! Offline-only FP diagnostic counters; enabled explicitly, never changes quote clock.
use std::{cell::{Cell,RefCell},time::Instant};
#[derive(Clone,Copy,Default,serde::Serialize)]pub struct Counter{pub calls:u64,pub wall_ns:u64}
thread_local!{static ENABLED:Cell<bool>=const{Cell::new(false)};static FRAME:RefCell<Option<[Counter;3]>>=const{RefCell::new(None)};}
pub fn set_enabled(v:bool){ENABLED.with(|s|s.set(v));}
pub struct Scope{stage:usize,start:Option<Instant>}
impl Scope{pub fn new(stage:usize)->Self{Self{stage,start:FRAME.with(|s|if s.borrow().is_some(){Some(Instant::now())}else{None})}}}
impl Drop for Scope{fn drop(&mut self){if let Some(start)=self.start{FRAME.with(|s|if let Some(stats)=s.borrow_mut().as_mut(){stats[self.stage].calls+=1;stats[self.stage].wall_ns+=start.elapsed().as_nanos()as u64;});}}}
#[derive(serde::Serialize)]pub struct Snapshot{pub whole_ns:u64,pub stages:[Counter;3]}
pub fn measure<R>(evaluate:impl FnOnce()->R)->(R,Option<Snapshot>){
 if !ENABLED.with(Cell::get){return(evaluate(),None)}
 struct Restore(Option<[Counter;3]>);impl Drop for Restore{fn drop(&mut self){FRAME.with(|s|*s.borrow_mut()=self.0.take());}}
 let restore=Restore(FRAME.with(|s|s.borrow_mut().replace([Counter::default();3])));
 let start=Instant::now();let result=evaluate();let whole_ns=start.elapsed().as_nanos()as u64;
 let stages=FRAME.with(|s|s.borrow().unwrap());drop(restore);(result,Some(Snapshot{whole_ns,stages}))
}
#[cfg(test)]mod tests{use super::*;#[test]fn counters_unwind_and_default_off(){assert!(measure(||1).1.is_none());set_enabled(true);let(_,s)=measure(||{let _a=Scope::new(1);});let s=s.unwrap();assert_eq!(s.stages[1].calls,1);assert!(s.stages.iter().map(|c|c.wall_ns).sum::<u64>()<=s.whole_ns);let _=std::panic::catch_unwind(||measure(||panic!("test")));assert!(FRAME.with(|s|s.borrow().is_none()));set_enabled(false);}}
