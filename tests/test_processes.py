import unittest
from bootscope import processes


def raw(ticks,start=1):
    return "16384\n31 (app ) worker) S "+"0 "*10+f"{ticks} 0 "+"0 "*6+f"{start} 0 128"


class ProcessTests(unittest.TestCase):
    def test_identity(self):
        first = dict(ms=1000,ticks={"cpu":[1,2,3,4]})
        prior = processes.aggregate(first,raw(11),None,5)
        self.assertEqual(first["processes"]["app ) worker"],dict(rss=2,cpu=None))
        for start,expected in ((1,25),(2,None)):
            point = dict(ms=6000,ticks={"cpu":[51,2,3,54]})
            processes.aggregate(point,raw(36,start),prior,5)
            self.assertEqual(point["processes"]["app ) worker"]["cpu"],expected)

    def test_same_name_distinct_pids(self):
        point = dict(ms=5000,ticks={"cpu":[1,2,3,4]})
        details = []
        processes.aggregate(point,raw(1)+"\n"+raw(5).splitlines()[1].replace("31 (","32 ("),None,5,details)
        self.assertEqual([row[0] for row in details],[31,32])
        self.assertEqual(point["processes"]["app ) worker"]["rss"],4)

    def test_stacks(self):
        rows = {str(i):dict(cpu=i,rss=20-i) for i in range(20)}
        colors,bars = processes.stacks([[dict(ms=3000,processes=rows)]])
        self.assertEqual(len(set(colors.values())),9)
        self.assertEqual(sum(v[0] for v in bars[0][2].values()),190)
        self.assertFalse(processes.parse("Permission denied"))

    def test_android_ps_and_restricted_stats(self):
        table = "PID RSS NAME\n31 512 com.android.full.name\n32 2048 restricted\n"
        for t in (1,2):
            text = "4096\n@@PS@@\n"+table+"@@STAT@@\n"+raw(t).splitlines()[1]
            point = dict(ms=t*1000,ticks={"cpu":[t,0,0,t]})
            details = []
            previous = processes.aggregate(point,text,previous if t>1 else None,1,details)
        self.assertEqual(details,[[31,"com.android.full.name",50,0.5],[32,"restricted",None,2]])
        self.assertEqual((point["listed"],point["readable"]),(2,1))

    def test_stock_ps_fallback(self):
        listing = "USER PID PPID VSZ RSS WCHAN ADDR S NAME\nsystem 123 1 5000 3072 wait 0 S system_server"
        self.assertEqual(processes.parse_ps(listing),{"123":("system_server",3)})
        sample = "@@PS@@\nPID RSS NAME\n31 2048 app\n@@STAT@@\n"+raw(5).splitlines()[1]
        self.assertEqual(processes.parse(sample)[("31",1)],("app",5,2))
