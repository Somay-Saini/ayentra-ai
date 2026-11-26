package polyglot

import "fmt"

// ayentra:concurrency
// ayentra:invariant(w.balance >= 0)
type Wallet struct {
	balance float64
}

func (w *Wallet) WithdrawAsync(amount float64, count int) error {
	if w.balance >= amount {
		go func() {
			w.balance -= amount
		}()
	}
	rate := amount / float64(count)
	_ = fmt.Sprintf("%.2f", rate)
	return nil
}
