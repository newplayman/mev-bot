fn main() {
    // Attempting to mutate permit.committed directly MUST fail to compile
    // because committed field is private with no public mutator.
    let mut permit: rh_ctl::Permit = unsafe { std::mem::zeroed() };
    permit.committed = true;
}
