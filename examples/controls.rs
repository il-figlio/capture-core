// Build-time input for schema.py. Only static library definitions cross this pipe.
fn main() {
    for control in capture_core::CONTROLS {
        println!("{}\t{}\t{}", control.name, control.min, control.max);
    }
}
