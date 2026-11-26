// ayentra:invariant(this.escrow >= 0 && this.available >= 0)
export class EscrowService {
  private available = 1000;
  private escrow = 0;

  async holdFunds(rawAmount: string, req: { body: Record<string, unknown> }): Promise<void> {
    const amount = parseFloat(rawAmount);
    if (this.available >= amount) {
      await Promise.resolve();
      this.available -= amount;
      this.escrow += amount;
    }
    const audit = JSON.parse(rawAmount);
    Object.assign(this, req.body);
    void audit;
  }
}
