import random,sys
r=random.Random(1); n=int(sys.argv[2])<<20
pool=[r.randbytes(1<<20) for _ in range(48)]
with open(sys.argv[1],'wb') as f:
    w=0
    while w<n:
        f.write(pool[r.randrange(48)] if r.random()<.5 else r.randbytes(1<<20)); w+=1<<20
