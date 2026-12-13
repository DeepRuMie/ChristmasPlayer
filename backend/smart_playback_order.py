"""STEP 12-9: BPM 우선 양방향 순환 정렬 및 A/B 대기열 유지."""
import json
import math
import random
from dataclasses import dataclass
from statistics import median

STATE_KEY = '_smart_order_v1'
EPS = 1e-8


def number(value, positive=False):
    # 잘못된 분석값을 0 BPM 또는 0 에너지로 취급하지 않는다.
    if type(value) not in (float, int) or not math.isfinite(value) or value < 0:
        return None
    return float(value) if not positive or value > 0 else None


def decode(value):
    try:
        data = json.loads(value) if isinstance(value, str) else value
        return data if isinstance(data, dict) else {}
    except (ValueError, TypeError):
        return {}


def local_tempo(beats, center):
    # 절충안의 분석 경계(논리적 중앙) 주변 ±6초에서 박자 간격 중앙값을 계산한다.
    if center is None or not isinstance(beats, list) or len(beats) < 5:
        return None
    intervals = []
    previous = None
    for raw in beats:
        t = number(raw)
        if t is None:
            previous = None
            continue
        if previous is not None:
            delta = t - previous
            if .25 <= delta <= 1.5 and abs((t + previous) / 2 - center) <= 6:
                intervals.append(delta)
        previous = t
    return 60 / median(intervals) if len(intervals) >= 4 else None


@dataclass(frozen=True)
class Features:
    sid: str
    bpm: float | None
    energy: float | None
    incoming: float | None
    outgoing: float | None
    corrected: bool = False
    local_in: bool = False
    local_out: bool = False


def features(sid, bpm, energy, analysis, modes, mode, *, outgoing_mode=None):
    bpm, energy = number(bpm, True), number(energy)
    analysis, modes = decode(analysis), decode(modes)
    structure = decode(analysis.get('structure'))
    beats = structure.get('beats')
    ai = number(structure.get('bpm'), True)

    def endpoint(m, start):
        ranges = modes.get(m)
        if not isinstance(ranges, list) or not ranges:
            return None
        row = ranges[0] if start else ranges[-1]
        return local_tempo(beats, number(row.get('start' if start else 'end'))) if isinstance(row, dict) else None

    inc, out = endpoint(mode, True), endpoint(mode, False)
    corrected = False
    # 두 경계 모두 AI BPM을 지지하고 기존 값과 약 두 배 관계일 때만 대표값을 교체한다.
    # 분석 원본 및 음원은 변경하지 않는다.
    if bpm is not None and ai is not None and inc is not None and out is not None:
        if (max(abs(inc-ai), abs(out-ai))/ai <= .08 and abs(bpm-ai)/ai > .25
                and min(abs(bpm*2-ai), abs(bpm/2-ai))/ai <= .08):
            bpm, corrected = ai, True
    if bpm is None:
        bpm = ai
    if outgoing_mode and outgoing_mode != mode:
        out = endpoint(outgoing_mode, False)
    return Features(sid, bpm, energy, inc if inc is not None else bpm,
                    out if out is not None else bpm, corrected, inc is not None, out is not None)


def difference(a, b, fallback=15.0):
    return abs(a-b) if a is not None and b is not None else fallback


def edge(a, b):
    # 전체 BPM 상한을 먼저 만족시킨 뒤 실제 전환 BPM과 에너지를 비교한다.
    g = difference(a.bpm, b.bpm)
    l = difference(a.outgoing, b.incoming)
    e = difference(a.energy, b.energy, .03)
    return (int(g > 15+EPS), max(0., g-15), int(l > 15+EPS), max(0., l-15),
            (l/10)**2 + (e/.03)**2)


def add(a, b):
    return tuple(x+y for x, y in zip(a,b))


def rotate(route, anchor):
    if anchor not in route:
        return list(route)
    i = route.index(anchor)
    return route[i:]+route[:i]


def _dp(order, fs, cap=None, *, anchor=None, focus_weight=0):
    # 두 단조 경로의 끝점을 상태로 유지한다. 이전 상태는 링크로 보존하여 경로를 복원한다.
    n = len(order)
    if n < 2:
        return ((0.,) if cap is None else (0,0.,0,0.,0.)), list(order)
    bpm = [fs[x].bpm for x in order]
    costs = [[edge(fs[x], fs[y]) for y in order] for x in order] if cap is not None else None
    # 선택곡의 출발 연결을 경로 탐색 중 직접 평가한다. 최종 회전만으로 처리하지 않는다.
    # 전체 BPM 위반은 항상 최우선이며, 나머지는 선택곡 가중치 또는 사전식 우선순위로 비교한다.
    focused = cap is not None and anchor in order and focus_weight != 0
    if focused:
        for i,x in enumerate(order):
            for j,y in enumerate(order):
                d=costs[i][j]
                f=_focus_edge(fs[x],fs[y]) if x==anchor else (0,0,0.,0.,0.,0.)
                if focus_weight < 0:
                    costs[i][j]=d[:2]+f+d[2:]
                else:
                    costs[i][j]=d[:2]+(d[2]+focus_weight*f[1],d[3]+focus_weight*f[2],
                        d[4]+focus_weight*((f[3]/10)**2+(f[4]/10)**2+(f[5]/.03)**2))
    initial = (0.,) if cap is None else (0,0.,0,0.,0.)
    if focused and focus_weight<0:
        initial=(0,0.,0,0,0.,0.,0.,0.,0,0.,0.)
    states = {(0,0):(initial,None)}

    def extend(cost, x, y):
        d = abs(bpm[x]-bpm[y])
        if cap is None:
            return (max(cost[0],d),)
        if d > cap+EPS:
            return None
        return add(cost,costs[x][y])

    for k in range(1,n-1):
        new = {}
        for (i,j),(score,link) in states.items():
            for key,value,up in (((k,j),extend(score,i,k),True),((i,k),extend(score,k,j),False)):
                if value is not None and (key not in new or value < new[key][0]):
                    new[key] = value,(link,k,up)
        states = new
    best = None
    for (i,j),(score,link) in states.items():
        value = extend(score,i,n-1)
        value = extend(value,n-1,j) if value is not None else None
        if value is not None and (best is None or value < best[0]):
            best = value,link
    if best is None:
        return None
    score,link = best
    up,down = [],[]
    while link:
        link,k,is_up = link
        (up if is_up else down).append(order[k])
    return score,[order[0]]+up[::-1]+[order[-1]]+down


def _route_cost(route, fs):
    total = (0,0.,0,0.,0.)
    for a,b in zip(route,route[1:]+route[:1]):
        total = add(total,edge(fs[a],fs[b]))
    return total


def insert_song(route, sid, fs, *, protect_head=False):
    # 기존 순서를 보존하며 상승/하강 방향에 맞는 연결 사이에 삽입한다.
    if not route:
        return [sid]
    if len(route)==1:
        return route+[sid]
    pairs = list(zip(route,route[1:]+route[:1]))
    indices = list(range(len(pairs)))
    if protect_head and len(indices)>1:
        indices = indices[1:]
    b = fs[sid].bpm
    if b is not None:
        monotonic = [i for i in indices if fs[pairs[i][0]].bpm is not None and fs[pairs[i][1]].bpm is not None
                     and min(fs[pairs[i][0]].bpm,fs[pairs[i][1]].bpm) <= b <= max(fs[pairs[i][0]].bpm,fs[pairs[i][1]].bpm)]
        if monotonic:
            indices = monotonic
        else:
            # 새 최고점/최저점은 기존 극점에 붙인다. 예약된 첫 연결은 예외적으로 보존한다.
            tempos=[fs[x].bpm for x in route if fs[x].bpm is not None]
            extreme=max(tempos) if tempos and b>max(tempos) else min(tempos) if tempos and b<min(tempos) else None
            near=[i for i in indices if extreme is not None and any(fs[x].bpm==extreme for x in pairs[i])]
            if near:
                indices=near
    def cost(i):
        a,z = pairs[i]
        old,one,two = edge(fs[a],fs[z]),edge(fs[a],fs[sid]),edge(fs[sid],fs[z])
        # 15 BPM를 넘지 못하는 경우에도 후보를 제외하지 않는다.
        return tuple(x+y-w for x,y,w in zip(one,two,old))+(i,)
    i = min(indices,key=cost)
    return route[:i+1]+[sid]+route[i+1:]


def _focus_edge(a,b):
    d=edge(a,b)
    return (d[0],d[2],d[3],difference(a.bpm,b.bpm),difference(a.outgoing,b.incoming),difference(a.energy,b.energy,.03))


def optimize(fs, anchor=None, *, focus=False, count=12):
    # 동일 BPM의 곡은 에너지 순 및 재현 가능한 여러 순서로 비교한다.
    known = [x for x in fs if fs[x].bpm is not None]
    unknown = [x for x in fs if fs[x].bpm is None]
    if len(known)<2:
        return rotate(known+unknown,anchor)
    base = sorted(known,key=lambda x:(fs[x].bpm,fs[x].energy if fs[x].energy is not None else 0,x))
    minimum = _dp(base,fs)[0][0]
    cap = min(15.,minimum+2.5) if minimum<=15 else minimum+2.5
    candidates = []
    focused_candidates = []
    for seed in range(max(1,count)):
        if seed==0:
            order=base
        else:
            rng=random.Random(seed)
            tie={x:rng.random() for x in base}
            order=sorted(base,key=lambda x:(fs[x].bpm,tie[x],x))
        solved=_dp(order,fs,cap)
        if solved is None:
            continue
        _,route=solved
        for sid in unknown:
            route=insert_song(route,sid,fs)
        candidates.append((_route_cost(route,fs),route))
        if focus and anchor in known:
            # 같은 BPM 순서에서도 선택곡의 다음 연결을 목적함수에 넣어 두 단조 경로를 다시 구성한다.
            # 강한 출발 우선 및 완만한 가중치 후보를 모두 검토한다.
            for weight in (-1, 3):
                focused=_dp(order,fs,cap,anchor=anchor,focus_weight=weight)
                if focused is None:
                    continue
                _,focused_route=focused
                for sid in unknown:
                    focused_route=insert_song(focused_route,sid,fs)
                focused_candidates.append((_route_cost(focused_route,fs),focused_route))
    if not candidates:
        return rotate(base+unknown,anchor)
    best=min(candidates,key=lambda p:p[0])
    if focus and anchor in fs and len(fs)>1:
        # 직접 선택 시 전체 경로 품질을 유지하는 후보 중 첫 연결을 우선한다.
        # 기존 후보를 남기고 동일한 전체 품질 허용 범위를 적용한다. 불필요한 순서 변경은 강제하지 않는다.
        qualified=[p for p in candidates+focused_candidates if p[0][:2]==best[0][:2] and p[0][2]<=best[0][2]+1 and p[0][3]<=best[0][3]+10]
        def key(p):
            r=rotate(p[1],anchor)
            return (*_focus_edge(fs[r[0]],fs[r[1]]),p[0])
        best=min(qualified,key=key)
    return rotate(best[1],anchor)


def _features_from_db(db, pm, state, current, ids):
    pid,mode=state['playlist_id'],state['selected_mode']
    # 큰 박자 배열은 경로 생성/삽입 때만 DB에서 읽는다. 자연 전환은 ID 배열만 사용한다.
    rows=db.execute('''SELECT a.song_id,a.bpm,a.energy,a.analysis_json,a.playback_modes_json
        FROM audio_analysis a JOIN playlist_songs p ON p.song_id=a.song_id WHERE p.playlist_id=?''',(pid,)).fetchall()
    result={}
    for r in rows:
        sid=r['song_id']
        if sid not in ids:
            continue
        am=decode(r['analysis_json']); modes=decode(r['playback_modes_json']); bpm=r['bpm']; energy=r['energy']
        outmode=None
        if current and sid==current['song_id']:
            outmode=current['playback_mode']
            pin=state['settings'].get('_current_analysis_pin')
            if isinstance(pin,dict) and (pin.get('playback_id'),pin.get('created_at'))==(current['playback_id'],current['created_at']):
                fields=pin.get('fields',{}); pinned=fields.get('analysis',{})
                if isinstance(pinned,dict) and outmode in ('A','B'):
                    # 현재 재생 중인 종료 구간만 고정된 분석 결과를 사용한다.
                    fresh=features(sid,bpm,energy,am,modes,mode)
                    frozen=features(sid,pinned.get('bpm'),pinned.get('energy'),pinned,fields.get('playback_modes',{}),outmode)
                    result[sid]=Features(sid,fresh.bpm,fresh.energy,fresh.incoming,frozen.outgoing,fresh.corrected,fresh.local_in,frozen.local_out)
                    continue
        result[sid]=features(sid,bpm,energy,am,modes,mode,outgoing_mode=outmode)
    for sid in ids:
        result.setdefault(sid,Features(sid,None,None,None,None))
    return result


def valid_plan(state):
    plan=state['settings'].get(STATE_KEY)
    if not isinstance(plan,dict) or plan.get('mode')!=state['selected_mode']:
        return None
    ids=plan.get('route')
    if not isinstance(ids,list) or any(not isinstance(x,str) or not x for x in ids) or len(ids)!=len(set(ids)):
        return None
    return ids


def remember(db,pm,state):
    # 드래그 및 자동 정렬을 끈 명령의 실제 대기열을 순환 경로로 보존한다.
    pid=state['playlist_id']; current=pm._current(db,pid)
    route=([current['song_id']] if current else [])+[r['song_id'] for r in pm._waiting(db,pid)]
    state['settings'][STATE_KEY]={'mode':state['selected_mode'],'route':route}


def sync_queue(db,pm,state,*,force=False,auto_order=True):
    pid=state['playlist_id']; current=pm._current(db,pid); rows=pm._waiting(db,pid)
    anchor=current['song_id'] if current else None
    waiting=[r['song_id'] for r in rows]
    ids=([anchor] if anchor else [])+waiting
    if not auto_order:
        remember(db,pm,state)
        return
    if not ids:
        remember(db,pm,state)
        return
    existing=valid_plan(state)
    if force or existing is None or not existing:
        fs=_features_from_db(db,pm,state,current,ids)
        route=optimize(fs,anchor,focus=bool(anchor))
        if not anchor:
            # 처음 시작할 때는 가장 느린 곡부터 시작한다.
            first=min(ids,key=lambda x:(fs[x].bpm is None,fs[x].bpm or 0,x))
            route=rotate(route,first)
    else:
        members=set(ids)
        route=[x for x in existing if x in members]
        if anchor in route:
            route=rotate(route,anchor)
        elif anchor:
            route=[anchor]+route
        if not anchor and route:
            # 재생 중인 곡이 없는 경우 이미 표시된 첫 대기곡을 보존한다.
            first=next((x for x in waiting if x in route),None)
            route=rotate(route,first)
        missing=[x for x in ids if x not in route]
        if missing:
            fs=_features_from_db(db,pm,state,current,ids)
            for sid in missing:
                route=insert_song(route,sid,fs,protect_head=bool(anchor and len(route)>1))
    desired=[x for x in route if x!=anchor]
    # 사용자 지정 고정 슬롯이 우선이다. 고정과 BPM 흐름이 충돌해도 수동 지정은 유지한다.
    locked={r['song_id'] for r in rows if r['is_locked']}
    free=iter(x for x in desired if x not in locked)
    desired=[r['song_id'] if r['is_locked'] else next(free) for r in rows]
    if desired!=waiting:
        by_id={r['song_id']:r['playback_id'] for r in rows}
        pm._set_positions(db,pid,[by_id[x] for x in desired])
    # 회전된 현재곡+대기열을 저장하면 다음 자연 전환에서 동일한 순환이 재현된다.
    state['settings'][STATE_KEY]={'mode':state['selected_mode'],'route':([anchor] if anchor else [])+desired}
