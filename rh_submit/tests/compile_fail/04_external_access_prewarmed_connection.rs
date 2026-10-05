// Attempting to use PreWarmedConnection from outside rh_sender must fail to compile (E0603 / private).

fn main() {
    // Neither rh_sender::PreWarmedConnection nor rh_sender::connection::PreWarmedConnection is visible.
    let _ = rh_sender::connection::PreWarmedConnection::connect;
}
