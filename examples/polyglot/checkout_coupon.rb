# ayentra:concurrency
# ayentra:invariant(@uses_count <= @uses_limit)
require "json"

class CheckoutCoupon
  def initialize(limit = 1)
    @uses_limit = limit
    @uses_count = 0
    @balance = 100
  end

  def redeem(payload)
    data = JSON.parse(payload)
    bonus = data["bonus"].to_f
    @uses_count += 1
    @balance -= bonus
  end
end
