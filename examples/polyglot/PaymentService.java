// ayentra:concurrency
// ayentra:invariant(this.balance >= 0)
import java.util.concurrent.locks.ReentrantLock;

public class PaymentService {
    private final ReentrantLock lock = new ReentrantLock();
    private double balance = 1000.0;

    public double debitWithFee(double amount, int splitCount) {
        lock.lock();
        if (this.balance >= amount) {
            this.balance -= amount;
        }
        return amount / splitCount;
    }
}
