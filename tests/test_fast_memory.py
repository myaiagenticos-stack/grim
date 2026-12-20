import os, sys, tempfile, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core.fast_memory import FastMemory

def bench(fn, n=2000):
    t0 = time.perf_counter()
    for _ in range(n):
        fn()
    return (time.perf_counter() - t0) / n * 1000

with tempfile.TemporaryDirectory() as d:
    mem = FastMemory(os.path.join(d, "t.db"))
    mem.remember("user_name", "Mirza", importance=10)
    mem.remember("favourite_os", "Zorin OS 18.2 Core on X11", importance=9)
    for i in range(10000):
        mem.remember(f"fact_{i}", f"Linux networking security note number {i}")
    mem.flush()
    assert mem.recall("user_name") == "Mirza"
    assert mem.search("favourite operating system zorin")[0][0] == "favourite_os"
    learned = mem.learn_from_text("My name is Mirza and my favourite distro is Zorin")
    assert "user_name" in learned
    mem.add_turn("user", "open VLC")
    print("stats:", mem.stats())
    print(f"cache recall : {bench(lambda: mem.recall('user_name')):.4f} ms/op")
    print(f"fts search   : {bench(lambda: mem.search('favourite zorin os'), 500):.4f} ms/op")
    print(f"context block: {bench(lambda: mem.context_block('zorin'), 500):.4f} ms/op")
    print("context:\n", mem.context_block("zorin"))
    mem.close()
    # persistence check
    mem2 = FastMemory(os.path.join(d, "t.db"))
    assert mem2.recall("favourite_os").startswith("Zorin")
    mem2.close()
with tempfile.TemporaryDirectory() as d:
    mem = FastMemory(os.path.join(d, "s.db"))
    assert mem.remember("shipping_address", "Home street").startswith("Remembered")
    assert mem.remember("opinion", "my opinion is Zorin").startswith("Remembered")
    assert mem.remember("secretary_name", "Sara").startswith("Remembered")
    assert mem.remember("note", "wifi= hunter2").startswith("Refused")
    assert mem.remember("wifi_password", "hunter2").startswith("Refused")
    assert mem.remember("pin_code", "1234").startswith("Refused")
    assert mem.remember("note2", "GROQ_API_KEY=abc123").startswith("Refused")
    mem.flush()
    assert mem.recall("shipping_address") == "Home street"
    assert mem.recall("note") is None
    mem.close()
print("ALL TESTS PASSED")
