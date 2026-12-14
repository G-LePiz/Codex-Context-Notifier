"""On-demand context analysis. Consume only timing, boundaries and token counts."""
from datetime import datetime
from math import ceil
from statistics import median

DAY = 86400
PERIODS = ((3600, 15), (21600, 90), (DAY, 300), (7*DAY, 2100))


def forecast(events, now, limit):
    # events run backwards. Sample immediately before each user input closes
    # the preceding exchange. Do not count intermediate tool calls as turns.
    samples, ends = [], []
    boundary = False
    for ts, kind, used, window in events:
        if now-ts > 3600 or kind == "compact":
            break
        if kind == "user":
            boundary = True
            continue
        if samples and (samples[-1][2] != window or not 0 <= samples[-1][0]-ts <= 900):
            break
        if boundary:
            ends.append(used)
            boundary = False
        samples.append((ts, used, window))
    result = {}
    if len(samples) < 3 or now-samples[0][0] > 900:
        return result
    ts, used, window = samples[0]
    changes = [a[1]-b[1] for a,b in zip(samples, samples[1:])]
    for index, delta in enumerate(changes[:8]):
        baseline = changes[index+1:index+11]
        if (len(baseline) >= 3 and now-samples[index][0] <= 900
                and delta >= max(window*.05, 3*median(map(abs,baseline)))):
            result.update(spike=delta, spikeAt=int(samples[index][0]))
            break
    if type(limit) is not int or limit <= 0:
        return result
    left = max(0,limit-used)
    elapsed = ts-samples[-1][0]
    growth = used-samples[-1][1]
    if elapsed >= 120 and growth > 0:
        result["minutes"] = ceil(left*elapsed/(60*growth))
    if len(ends) >= 3 and ends[0] > ends[-1]:
        result["turns"] = ceil(left*(len(ends)-1)/(ends[0]-ends[-1]))
    return result


def analyze(events, now, limit):
    buckets = [{} for _ in PERIODS]
    recent, entries = [], []
    after = pending = None
    segment = 0
    for ts, kind, used, window in events:
        if ts > now:
            continue
        if ts < now-7*DAY:
            break
        if ts >= now-3600:
            recent.append((ts,kind,used,window))
        if kind == "user":
            continue
        if kind == "compact":
            # Some sessions log both compacted and context_compacted.
            if pending and abs(pending["stamp"]-ts) <= 5:
                continue
            segment += 1
            pending = dict(stamp=int(ts), after=after[0] if after else None)
            if len(entries)<5:
                entries.append(pending)
            after = None
            continue
        if pending:
            pending["before"] = used
            pending = None
        if after and after[1]!=window:
            segment += 1
        after = used,window
        for i,(span,step) in enumerate(PERIODS):
            if now-ts <= span:
                buckets[i].setdefault(int(ts//step), [int(ts),min(100,100*used/window),segment])
    graphs = [sorted(b.values()) for b in buckets]
    return dict(graphs=graphs, points=graphs[2], entries=entries,
                **forecast(recent, now, limit))
