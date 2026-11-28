// ayentra:concurrency
// ayentra:invariant(available >= 0)
#include <mutex>
#include <cstring>

struct OrderBook {
    std::mutex mu;
    double balance = 1000.0;

    void fillOrder(const char* clientTag, double amount, int shards) {
        mu.lock();
        char label[32];
        strcpy(label, clientTag);
        double perShard = amount / shards;
        balance -= perShard;
    }
};
