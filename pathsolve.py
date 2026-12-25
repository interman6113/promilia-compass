"""Open symmetric travelling-salesperson path with a fixed origin and a free finish."""
from __future__ import annotations
import time
import numpy as np


def _reverse_tours(order, costs, cancel):
    order=np.asarray(order,dtype=np.intp)
    for _ in range(100):
        if cancel():
            break
        i=order[:-1]
        j=order[1:]
        d=costs[i,j]
        gain=(d[:,None]+d[None,:]-costs[i[:,None],i[None,:]]-costs[j[:,None],j[None,:]])
        np.fill_diagonal(gain,-np.inf)
        a,b=divmod(int(np.argmax(gain)),len(i))
        if a>b:a,b=b,a
        if b<=a+1 or gain[a,b]<.001:break
        order[a+1:b+1]=order[a+1:b+1][::-1]
    return float(costs[order[:-1],order[1:]].sum()),order


def distances(points,origin):
    here=np.vstack((origin,points))
    n=len(here)+1
    out=np.zeros((n,n))
    out[:-1,:-1]=np.linalg.norm(here[:,None,:]-here[None,:,:],axis=-1)
    return out


def quick_path(costs,previous=(),cancel=lambda:False):
    """Always have a complete usable path before asking the exact solver."""
    n=len(costs)
    if n<=3:
        return tuple(range(n-2))
    best=None
    if len(previous)==n-2 and set(previous)==set(range(n-2)):
        best=_reverse_tours([0]+[int(x)+1 for x in previous]+[n-1],costs,cancel)
    for first in np.argsort(costs[0,1:-1])[:6]+1:
        if cancel():
            if best is None:
                return tuple(range(n-2))
            break
        order=[0,first]
        used=np.zeros(n,bool)
        used[[0,first,n-1]]=True
        while len(order)<n-1:
            c=costs[order[-1]].copy()
            c[used]=np.inf
            p=int(c.argmin())
            used[p]=True
            order.append(p)
        score,path=_reverse_tours(order+[n-1],costs,cancel)
        if best is None or score<best[0]:
            best=score,path
    return tuple(int(i)-1 for i in best[1][1:-1])


def _components(n,i,j,active):
    # Join start and finish with an implicit, fixed edge to create one cycle.
    adj=[[] for _ in range(n)]
    adj[0].append(n-1)
    adj[-1].append(0)
    for a,b in zip(i[active].tolist(),j[active].tolist()):
        adj[a].append(b)
        adj[b].append(a)
    seen=set()
    for node in range(n):
        if node in seen:
            continue
        comp={node}
        q=[node]
        while q:
            for k in adj[q.pop()]:
                if k not in comp:
                    comp.add(k)
                    q.append(k)
        seen.update(comp)
        if 0 not in comp and len(comp)>2:
            yield frozenset(comp)


def exact_path(costs,seed,seconds=1.4,cancel=lambda:False):
    """Return (sequence, optimum verified). A timeout keeps a valid incumbent.

    Vertices 1..k are pending spots. The two endpoints (0 and k+1) have degree
    one. The latter has zero cost and permits any last egg, with no return trip.
    All other vertices have degree two. A separation loop cuts disjoint cycles.
    """
    import highspy as hp
    deadline=time.monotonic()+seconds
    n=len(costs)
    if n<=3:
        return tuple(range(n-2)),True
    feasible=tuple(seed)
    i,j=np.triu_indices(n,1)
    ok=(i!=0)|(j!=n-1)
    i,j=i[ok].astype(np.int32),j[ok].astype(np.int32)
    m=len(i)
    solver=hp.Highs()
    solver.setOptionValue("output_flag",False)
    # Also stop inside a long native solve when a different layer is selected.
    def interrupt_if_obsolete(event):
        if cancel():
            event.interrupt()
    solver.cbSimplexInterrupt.subscribe(interrupt_if_obsolete)
    solver.cbMipInterrupt.subscribe(interrupt_if_obsolete)
    solver.setOptionValue("threads",1)
    solver.setOptionValue("mip_rel_gap",.00000001)
    solver.setOptionValue("random_seed",17)
    rhs=np.full(n,2.)
    rhs[[0,-1]]=1.
    solver.addRows(n,rhs,rhs,0,np.zeros(n+1,np.int32),np.empty(0,np.int32),np.empty(0))
    col=np.stack([i,j],axis=1).ravel()
    solver.addCols(m,costs[i,j],np.zeros(m),np.ones(m),2*m,
                   np.arange(0,2*m+1,2,dtype=np.int32),col,np.ones(2*m))
    integer=False
    added=set()
    def make_integer():
        solver.changeColsIntegrality(m,np.arange(m,dtype=np.int32),np.ones(m,np.uint8))
        path=[0]+[x+1 for x in feasible]+[n-1]
        mat=np.zeros_like(costs)
        mat[path[1:],path[:-1]]=1.
        solver.setSolution(m,np.arange(m,dtype=np.int32),(mat+mat.T)[i,j])
    for _ in range(90):
        remaining=deadline-time.monotonic()
        if remaining<=0 or cancel():
            break
        solver.setOptionValue("time_limit",max(.01,remaining))
        solver.run()
        if cancel():
            break
        status=solver.getModelStatus()
        solved=status==hp.HighsModelStatus.kOptimal
        values=solver.getSolution()
        if not values.value_valid:
            break
        x=np.array(values.col_value)
        complete=bool(np.all(np.abs(x-np.round(x))<1e-5))
        new=set()
        for threshold in ((.5,) if complete else (1e-5,.24999,.50001,.74999,.99999)):
            for group in _components(n,i,j,x>threshold):
                if group in added or group in new:
                    continue
                inside=np.zeros(n,bool)
                inside[list(group)]=True
                internal=inside[i]&inside[j]
                if x[internal].sum() > len(group)-1+1e-6:
                    new.add(group)
        if not new and complete:
            adj=[[] for _ in range(n)]
            for u,v in zip(i[x>.5].tolist(),j[x>.5].tolist()):
                adj[u].append(v)
                adj[v].append(u)
            path=[0]
            while len(path)<n:
                candidates=[v for v in adj[path[-1]] if v not in path]
                if len(candidates)!=1:
                    break
                path.append(candidates[0])
            if len(path)==n and path[-1]==n-1:
                opt=tuple(v-1 for v in path[1:-1])
                if solved or length(costs,opt)<=length(costs,feasible):
                    return opt,solved
            break
        if new:
            for group in new:
                inside=np.zeros(n,bool)
                inside[list(group)]=True
                indices=np.flatnonzero(inside[i]&inside[j]).astype(np.int32)
                solver.addRow(-hp.kHighsInf,len(group)-1,len(indices),indices,np.ones(len(indices)))
            added.update(new)
            continue
        if not integer:
            integer=True
            make_integer()
        else:
            break
    return feasible,False


def length(costs,path):
    order=[0]+[int(i)+1 for i in path]+[len(costs)-1]
    return float(costs[order[:-1],order[1:]].sum())
