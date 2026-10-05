use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::PyInt;
use ruint::aliases::U256;

#[inline]
pub fn py_to_u256(val: &Bound<PyAny>) -> PyResult<U256> {
    if let Ok(v) = val.extract::<u128>() {
        return Ok(U256::from(v));
    }
    let bytes_obj = val.call_method1("to_bytes", (32, "little"))?;
    let slice: &[u8] = bytes_obj.extract()?;
    if slice.len() != 32 {
        return Err(PyValueError::new_err("Invalid byte length for U256"));
    }
    Ok(U256::from_le_slice(slice))
}

#[inline]
pub fn u256_to_py<'py>(py: Python<'py>, val: U256) -> PyResult<Bound<'py, PyAny>> {
    let limbs = val.as_limbs();
    if limbs[2] == 0 && limbs[3] == 0 {
        let v128 = (limbs[0] as u128) | ((limbs[1] as u128) << 64);
        return Ok(v128.into_pyobject(py)?.into_any());
    }
    let le_bytes = val.to_le_bytes::<32>();
    let int_type = py.get_type::<PyInt>();
    let obj = int_type.call_method1("from_bytes", (le_bytes.as_slice(), "little"))?;
    Ok(obj)
}
