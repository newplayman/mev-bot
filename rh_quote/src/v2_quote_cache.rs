//! Bounded memoization of V2/V2 arithmetic only. No candidate, clock, gate or USD result is cached.
use crate::types::{GridLegInfo, PoolQuoteMeta, QuoteResult};
use rh_core::{amm_state::PoolState, types::PoolId, v2_math::V2FeeTable};
use ruint::aliases::U256;
use std::collections::HashMap;

#[derive(Clone, Debug, PartialEq)]
struct Inputs {
    cheap_meta: PoolQuoteMeta,
    expensive_meta: PoolQuoteMeta,
    cheap_state: PoolState,
    expensive_state: PoolState,
    fee_table: Option<V2FeeTable>,
}
impl Inputs {
    fn matches(&self, a: &PoolQuoteMeta, b: &PoolQuoteMeta, sa: &PoolState, sb: &PoolState, fee: Option<&V2FeeTable>) -> bool {
        self.cheap_meta == *a && self.expensive_meta == *b && self.cheap_state == *sa && self.expensive_state == *sb && self.fee_table.as_ref() == fee
    }
}
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub(crate) struct ArithmeticKey {
    pub quote: [u8;20], pub base: [u8;20], pub amount: U256,
    pub decimals: u8, pub direction: u8, pub word_steps: bool,
}
struct Entry {
    inputs: Inputs,
    quotes: HashMap<ArithmeticKey, (QuoteResult, GridLegInfo)>,
}
/// Full-value equality of all state/meta/fee inputs avoids assumed revision or dirty-bit correctness.
/// Only inputs consumed by the V2 arithmetic layer are memoized. Market/tax/provenance stay upstream.
#[derive(Default)]
pub struct V2QuoteCache {
    pairs: HashMap<(PoolId,PoolId),Entry>,
    #[cfg(test)] hits: usize,
    #[cfg(test)] misses: usize,
}
impl V2QuoteCache {
    #[allow(clippy::too_many_arguments)]
    pub(crate) fn get_or_compute<F>(&mut self, a: &PoolQuoteMeta, b: &PoolQuoteMeta, sa: &PoolState, sb: &PoolState, fee: Option<&V2FeeTable>, key: ArithmeticKey, calculate: F) -> (QuoteResult,GridLegInfo)
    where F: FnOnce() -> (QuoteResult,GridLegInfo) {
        let pair=(a.pool,b.pool);
        let eligible=a.is_v2 && b.is_v2 && !a.is_v3 && !b.is_v3 && !a.is_v4 && !b.is_v4;
        if !eligible { return calculate(); }
        if let Some(entry)=self.pairs.get(&pair) {
            if entry.inputs.matches(a,b,sa,sb,fee) {
                if let Some(result)=entry.quotes.get(&key) {
                    #[cfg(test)] {self.hits+=1;}
                    return result.clone();
                }
            }
        }
        #[cfg(test)] {self.misses+=1;}
        // Full cache clears bound memory and never change semantics; next access recomputes.
        if !self.pairs.contains_key(&pair) && self.pairs.len()>=32 {self.pairs.clear();}
        let entry=self.pairs.entry(pair).or_insert_with(|| Entry {inputs:Inputs {cheap_meta:a.clone(),expensive_meta:b.clone(),cheap_state:sa.clone(),expensive_state:sb.clone(),fee_table:fee.cloned()},quotes:HashMap::new()});
        if !entry.inputs.matches(a,b,sa,sb,fee) {
            entry.inputs=Inputs {cheap_meta:a.clone(),expensive_meta:b.clone(),cheap_state:sa.clone(),expensive_state:sb.clone(),fee_table:fee.cloned()};entry.quotes.clear();
        }
        if entry.quotes.len()>=64 {entry.quotes.clear();}
        let result=calculate();entry.quotes.insert(key,result.clone());result
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use rh_core::types::Venue;
    fn state(meta:&PoolQuoteMeta)->PoolState {
        PoolState {pool:meta.pool,venue:Venue::V2,pair:(meta.token0,meta.token1),price:1.0,block_number:1,tx_hash:None,log_index:None,updated_local_monotonic_ns:1,updated_wall_utc:1.0,reserve0:Some(U256::from(1000)),reserve1:Some(U256::from(1000)),sqrt_price_x96:None,liquidity:None,tick:None,logs_in_block:1,block_to_local_latency_ms:None,update_count:0,tx_index:None,v4_swap_fee_zfo:None,v4_swap_fee_ofz:None,reserve_source_tx:None,reserve_source_log_index:None,reserve_source_block:None}
    }
    fn key()->ArithmeticKey {ArithmeticKey {quote:[1;20],base:[2;20],amount:U256::from(100),decimals:6,direction:1,word_steps:false}}
    fn result()->(QuoteResult,GridLegInfo) {(QuoteResult {ok:true,reason:"OK".into(),size_quote_units:U256::from(100),..Default::default()},GridLegInfo::default())}
    fn metas()->(PoolQuoteMeta,PoolQuoteMeta) {(PoolQuoteMeta::new(PoolId::Address([3;20]),[1;20],[2;20],Some(30),false,false),PoolQuoteMeta::new(PoolId::Address([4;20]),[1;20],[2;20],Some(30),false,false))}
    #[test]
    fn v2_cache_exact_dependencies_and_non_v2_fallback() {
        let (a,b)=metas();let sa=state(&a);let sb=state(&b);let mut cache=V2QuoteCache::default();
        let first=cache.get_or_compute(&a,&b,&sa,&sb,None,key(),result);
        let second=cache.get_or_compute(&a,&b,&sa,&sb,None,key(),||panic!("unchanged arithmetic must reuse"));
        assert_eq!(first,second);assert_eq!((cache.hits,cache.misses),(1,1));
        let mut changed=sa.clone();changed.updated_local_monotonic_ns+=1;
        cache.get_or_compute(&a,&b,&changed,&sb,None,key(),result);assert_eq!(cache.misses,2);
        let mut changedmeta=a.clone();changedmeta.factory=Some([9;20]);
        cache.get_or_compute(&changedmeta,&b,&changed,&sb,None,key(),result);assert_eq!(cache.misses,3);
        let fee=V2FeeTable::default();cache.get_or_compute(&changedmeta,&b,&changed,&sb,Some(&fee),key(),result);assert_eq!(cache.misses,4);
        let mut k=key();k.amount+=U256::from(1);cache.get_or_compute(&changedmeta,&b,&changed,&sb,Some(&fee),k,result);assert_eq!(cache.misses,5);
        let mut fee2=fee.clone();fee2.factories.insert([9;20],rh_core::v2_math::V2FeeTableEntry {fee_numerator:31,fee_denominator:10000,source:"fixture".into(),verified:true});
        cache.get_or_compute(&changedmeta,&b,&changed,&sb,Some(&fee2),k,result);assert_eq!(cache.misses,6);
        let mut reserve=changed.clone();reserve.reserve0=Some(U256::from(999));
        cache.get_or_compute(&changedmeta,&b,&reserve,&sb,Some(&fee2),k,result);assert_eq!(cache.misses,7);
        let mut v3=a.clone();v3.is_v3=true;v3.is_v2=false;
        for _ in 0..2 {cache.get_or_compute(&v3,&b,&sa,&sb,None,key(),result);}
        assert_eq!(cache.misses,7,"V3 bypasses all V2 memoization");
    }
    #[test]
    fn v2_cache_every_call_coordinate_and_memory_caps() {
        let (a,b)=metas();let sa=state(&a);let sb=state(&b);let mut cache=V2QuoteCache::default();
        for i in 0..6 {let mut k=key();match i {0=>k.quote=[7;20],1=>k.base=[7;20],2=>k.amount=U256::from(101),3=>k.decimals=18,4=>k.direction=2,_=>k.word_steps=true};cache.get_or_compute(&a,&b,&sa,&sb,None,k,result);}
        assert_eq!(cache.misses,6,"all grid coordinates have distinct keys");
        for i in 0..100 {let mut k=key();k.amount=U256::from(i);cache.get_or_compute(&a,&b,&sa,&sb,None,k,result);}
        assert!(cache.pairs.values().all(|e|e.quotes.len()<=64));
        for i in 0..40 {let mut a=a.clone();a.pool=PoolId::Address([i;20]);let sa=state(&a);cache.get_or_compute(&a,&b,&sa,&sb,None,key(),result);}
        assert!(cache.pairs.len()<=32);
    }
}
