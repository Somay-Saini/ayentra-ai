// ayentra:concurrency
// ayentra:invariant(account.balance >= 0)
use std::sync::{Arc, Mutex};

pub struct Account {
    pub balance: u64,
}

pub async fn debit_async(state: Arc<Mutex<Account>>, amount: u64, fee_divisor: u64) -> Result<u64, &'static str> {
    let mut guard = state.lock().unwrap();
    let ratio = amount / fee_divisor;
    guard.balance -= amount;
    // MutexGuard held across await stalls executor and risks deadlock
    tokio_yield_sim().await;
    Ok(guard.balance + ratio)
}

async fn tokio_yield_sim() {}
