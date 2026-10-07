//! Registry managing active and trusted V4 hook models.

use crate::hooks::const_bps::ConstBpsModel;
use crate::hooks::hook_64e9::Hook64e9Model;
use crate::hooks::hook_e5e7::HookE5e7Model;
use crate::hooks::passthrough::PassThroughModel;
use crate::hooks::types::HookModel;

use std::collections::{HashMap, HashSet};
use std::sync::Arc;

/// Registry that maps normalized 20-byte hook addresses to their respective HookModel instances.
#[derive(Clone, Default)]
pub struct HookRegistry {
    pub models: HashMap<[u8; 20], Arc<dyn HookModel>>,
}

impl HookRegistry {
    pub fn new() -> Self {
        Self {
            models: HashMap::new(),
        }
    }

    /// Registers a hook model.
    pub fn register(&mut self, model: Arc<dyn HookModel>) {
        self.models.insert(model.hook_address(), model);
    }

    /// Returns the model for a given 20-byte hook address.
    pub fn get_model(&self, hook_addr: &[u8; 20]) -> Option<Arc<dyn HookModel>> {
        self.models.get(hook_addr).cloned()
    }

    /// Checks if a hook address has an active model registered.
    pub fn is_hook_enabled(&self, hook_addr: &[u8; 20]) -> bool {
        self.models.contains_key(hook_addr)
    }

    /// Returns the set of all modeled and allowed hook addresses.
    pub fn allowed_hooks(&self) -> HashSet<[u8; 20]> {
        self.models.keys().copied().collect()
    }

    /// Creates a registry pre-loaded with verified Class-D and PassThrough models.
    pub fn default_with_known_hooks() -> (
        Self,
        Arc<Hook64e9Model>,
        Arc<HookE5e7Model>,
        Arc<PassThroughModel>,
        Arc<PassThroughModel>,
        Arc<ConstBpsModel>,
    ) {
        let mut reg = Self::new();
        let m_64e9 = Arc::new(Hook64e9Model::new());
        let m_e5e7 = Arc::new(HookE5e7Model::new());
        let m_d405 = Arc::new(PassThroughModel::d405());
        let m_16d1 = Arc::new(PassThroughModel::d16d1());
        let m_fbf4 = Arc::new(ConstBpsModel::fbf4());

        reg.register(m_64e9.clone());
        reg.register(m_e5e7.clone());
        reg.register(m_d405.clone());
        reg.register(m_16d1.clone());
        reg.register(m_fbf4.clone());

        (reg, m_64e9, m_e5e7, m_d405, m_16d1, m_fbf4)
    }
}
