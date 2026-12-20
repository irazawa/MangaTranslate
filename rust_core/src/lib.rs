mod geometry;
mod imaging;
mod project;

use pyo3::prelude::*;

#[pyfunction]
fn health_check() -> bool {
    true
}

#[pymodule]
fn mangatranslate_rs(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add("API_VERSION", 1_u32)?;
    module.add("__version__", env!("CARGO_PKG_VERSION"))?;
    module.add_function(wrap_pyfunction!(health_check, module)?)?;
    geometry::register(module)?;
    imaging::register(module)?;
    project::register(module)?;
    Ok(())
}
