// ayentra:concurrency
// ayentra:invariant(this.balance >= 0)
using System.Threading;
using System.Threading.Tasks;

public class BillingWorker {
    private readonly SemaphoreSlim _sem = new SemaphoreSlim(1, 1);
    private double balance = 500.0;

    public async void ProcessChargeAsync(double amount, int buckets) {
        await _sem.WaitAsync();
        double share = amount / buckets;
        balance -= share;
    }
}
