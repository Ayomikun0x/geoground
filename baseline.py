"""Strong free baseline: morphology + component filter.
Published bar miners must beat. No ML weights, deterministic, CPU.
Upgrade path: HOT fAIr (AGPL-3.0 platform; per-model licence check
required) replaces the threshold stage. No fAIr code/weights shipped.
"""
from protocol import empty_mask, baseline_miner

def components(mask):
    h,w=len(mask),len(mask[0]); seen=[[0]*w for _ in range(h)]; comps=[]
    for y in range(h):
        for x in range(w):
            if mask[y][x] and not seen[y][x]:
                stack=[(y,x)]; seen[y][x]=1; cells=[]
                while stack:
                    cy,cx=stack.pop(); cells.append((cy,cx))
                    for dy,dx in ((1,0),(-1,0),(0,1),(0,-1)):
                        ny,nx=cy+dy,cx+dx
                        if 0<=ny<h and 0<=nx<w and mask[ny][nx] and not seen[ny][nx]:
                            seen[ny][nx]=1; stack.append((ny,nx))
                comps.append(cells)
    return comps

def strong_baseline(view, min_area=6):
    base=baseline_miner(view); h,w=len(base),len(base[0])
    # close holes: majority
    closed=[row[:] for row in base]
    for y in range(h):
        for x in range(w):
            n=sum(base[ny][nx] for ny in range(max(0,y-1),min(h,y+2)) for nx in range(max(0,x-1),min(w,x+2)))
            if n>=6: closed[y][x]=1
    out=empty_mask(h,w)
    for cells in components(closed):
        if len(cells)>=min_area:
            for y,x in cells: out[y][x]=1
    return out
