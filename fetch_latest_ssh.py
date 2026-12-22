import datetime
import earthaccess

earthaccess.login(strategy="environment")
end = datetime.date.today()


def begin(g):
    return g['umm']['TemporalExtent']['RangeDateTime']['BeginningDateTime']


def newest(short_name, days):
    start = end - datetime.timedelta(days=days)
    res = earthaccess.search_data(short_name=short_name, temporal=(start.isoformat(), end.isoformat()))
    print(short_name, '->', begin(max(res, key=begin))[:10] if res else 'no files in the last %d days' % days)
    return max(res, key=begin) if res else None


def latest(short_name, days, folder):
    g = newest(short_name, days)
    if g:
        print('  downloaded', earthaccess.download([g], local_path=folder))


latest('NASA_SSH_REF_SIMPLE_GRID_V11', 30, './ssh_data')

# OSCAR surface currents come in a near-real-time stream (about 2 days behind) and an interim one
# (better inputs, up to about a month behind). The NRT stream pauses at times: no new day after
# 2026-11-30 while interim reached 2026-12-02 (PO.DAAC virtual directory, checked 2026-12-22);
# earlier pauses in Aug 2024, Nov 2025 and from Mar 2026. So take the newer day of the two,
# interim on a tie, and look back 60 days so that a pause never leaves the build without currents.
best = None
for rank, short_name in ((0, 'OSCAR_L4_OC_NRT_V2.0'), (1, 'OSCAR_L4_OC_INTERIM_V2.0')):
    g = newest(short_name, 60)
    if g and (best is None or (begin(g)[:10], rank) > best[0]):
        best = ((begin(g)[:10], rank), short_name, g)
if best:
    print('OSCAR: using', best[1], best[0][0])
    print('  downloaded', earthaccess.download([best[2]], local_path='./oscar_data'))
else:
    print('::warning::no OSCAR file in the last 60 days; build_ssh_live.py keeps the last currents')
