"""性质/确定性随机测试：不变量而非单点断言。固定 seed 可复现。"""
import json, os, random, sys, tempfile, threading, unittest
from datetime import datetime, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from gateway.face_match import SAMPLES, AttendanceSimulator, make_event
from gateway.focus_sim import FocusSim
from gateway.local_store import LocalStore
from gateway.pre_scheduler import check_due
from gateway.rule_engine import RuleEngine
from gateway.sensor_sim import SensorSim
T0=1700000000.0
def make_engine(case,rules):
    fd,path=tempfile.mkstemp(suffix='.json'); case.addCleanup(lambda: os.path.exists(path) and os.unlink(path))
    with os.fdopen(fd,'w',encoding='utf-8') as f: json.dump({'rules':rules},f)
    return RuleEngine(path)
def rule(**kw):
    r={'id':1,'name':'R1','enabled':True,'conditions':[{'metric':'co2','operator':'>','value':1000,'hysteresis':50}],'actions':[{'device':'fresh_air','action':'on','params':{}}]}; r.update(kw); return r
class TestRuleProperties(unittest.TestCase):
    def test_random_sequences_no_duplicate_rising_edge(self):
        for seed in range(20):
            with self.subTest(seed=seed):
                rng=random.Random(seed); e=make_engine(self,[rule()]); triggered=False; fires=0
                for i in range(300):
                    v=rng.choice([800,940,950,960,1000,1001,1100,1300])
                    events=e.evaluate({'co2':v},now=T0+i*5)
                    if triggered:
                        self.assertEqual(events,[])
                        if v<=950: triggered=False
                    elif v>1000:
                        self.assertEqual(len(events),1); triggered=True; fires+=1
                    else: self.assertEqual(events,[])
                self.assertGreater(fires,0)
    def test_random_duration_never_fires_early(self):
        for seed in range(12):
            with self.subTest(seed=seed):
                rng=random.Random(100+seed); e=make_engine(self,[rule(duration_s=60)])
                since=None
                for i in range(200):
                    v=rng.choice([900,1100]); events=e.evaluate({'co2':v},now=T0+i*5)
                    if v>1000:
                        if since is None: since=i*5
                        if events: self.assertGreaterEqual(i*5-since,60)
                    else: since=None; self.assertEqual(events,[])
    def test_grace_monotonicity(self):
        # grace 越大，同一序列首次触发不晚于 grace 小者
        seq=[1100,900,1100,900,1100,1100,1100,1100]
        first={}
        for grace in (0,1,2,5):
            e=make_engine(self,[rule(duration_s=15,grace_ticks=grace)]); first[grace]=None
            for i,v in enumerate(seq):
                if e.evaluate({'co2':v},now=T0+i*5): first[grace]=i; break
        vals=[first[g] if first[g] is not None else 999 for g in (0,1,2,5)]
        self.assertEqual(vals,sorted(vals,reverse=True))
    def test_multiple_rules_independent_random(self):
        rules=[rule(),dict(rule(),id=2,conditions=[{'metric':'light','operator':'<','value':300}])]
        e=make_engine(self,rules); rng=random.Random(7); seen={1:0,2:0}
        for i in range(200):
            for ev in e.evaluate({'co2':rng.choice([900,1100]),'light':rng.choice([200,500])},now=T0+i*5): seen[ev['rule']['id']]+=1
        self.assertGreater(seen[1],0); self.assertGreater(seen[2],0)
    def test_disabled_rules_never_fire_random(self):
        e=make_engine(self,[rule(enabled=False)]); rng=random.Random(1)
        for i in range(100): self.assertEqual(e.evaluate({'co2':rng.randint(0,3000)},now=T0+i),[])
    def test_missing_metric_random_no_crash(self):
        e=make_engine(self,[rule()]); rng=random.Random(2)
        for i in range(100): self.assertEqual(e.evaluate({rng.choice(['x','y']):rng.randint(0,9)},now=T0+i),[])
class TestSensorProperties(unittest.TestCase):
    def readings(self,scenario,n=240,seed=42,hour=9):
        sim=SensorSim(scenario,seed=seed); base=datetime(2026,12,10,hour,0)
        return [sim.next_reading(now=base+timedelta(seconds=5*i)) for i in range(n)]
    def test_normal_ranges_long_run(self):
        for r in self.readings('normal',720):
            self.assertTrue(16<=r['temperature']<=32); self.assertTrue(30<=r['humidity']<=65)
            self.assertTrue(420<=r['light']<=580); self.assertGreaterEqual(r['co2'],400)
            self.assertTrue(0<=r['occupancy']<=35); self.assertFalse(r['smoke'])
    def test_empty_always_zero_occupancy(self):
        self.assertTrue(all(r['occupancy']==0 for r in self.readings('empty',200)))
    def test_light_low_always_below_threshold(self):
        self.assertTrue(all(150<=r['light']<=250 for r in self.readings('light-low',200)))
    def test_co2_high_eventually_above_threshold(self):
        rs=self.readings('co2-high',60); self.assertTrue(any(r['co2']>1000 for r in rs[12:]))
    def test_smoke_only_in_window(self):
        rs=self.readings('smoke',20)
        for i,r in enumerate(rs): self.assertEqual(r['smoke'],15<=(i+1)*5<35)
    def test_determinism_same_seed(self):
        self.assertEqual(self.readings('normal',50,seed=9),self.readings('normal',50,seed=9))
    def test_occupancy_step_bounded(self):
        rs=self.readings('normal',300)
        for a,b in zip(rs,rs[1:]): self.assertLessEqual(abs(b['occupancy']-a['occupancy']),3)
    def test_unknown_scenario_behaves_normal_ranges(self):
        for r in self.readings('unknown-x',100): self.assertTrue(420<=r['light']<=580 and not r['smoke'])
class TestStoreProperties(unittest.TestCase):
    def store(self):
        d=tempfile.mkdtemp(); self.addCleanup(lambda: __import__('shutil').rmtree(d,ignore_errors=True))
        s=LocalStore(os.path.join(d,'b.db')); self.addCleanup(s.close); return s
    def test_bulk_5000_order_and_partial_replay(self):
        s=self.store(); ids=[s.buffer_reading({'ts':str(i),'seq':i}) for i in range(5000)]
        self.assertEqual(s.pending_count(),5000); first=s.pending_readings(1000)
        self.assertEqual([p['seq'] for _,p in first],list(range(1000)))
        s.mark_replayed(ids[:2500]); self.assertEqual(s.pending_count(),2500)
        self.assertEqual(s.pending_readings(1)[0][1]['seq'],2500)
    def test_concurrent_bulk_no_loss(self):
        s=self.store(); threads=[threading.Thread(target=lambda base=b:[s.buffer_reading({'ts':str(base+i),'seq':base+i}) for i in range(250)]) for b in range(0,2000,250)]
        [t.start() for t in threads]; [t.join() for t in threads]
        self.assertEqual(s.pending_count(),2000)
        seqs={p['seq'] for _,p in s.pending_readings(5000)}; self.assertEqual(seqs,set(range(2000)))
    def test_alarm_bulk_isolated(self):
        s=self.store()
        for i in range(1000): s.buffer_alarm({'ts':str(i),'seq':i})
        self.assertEqual((s.pending_alarm_count(),s.pending_count()),(1000,0))
    def test_replay_idempotent_unknown_ids(self):
        s=self.store(); i=s.buffer_reading({'ts':'x'}); s.mark_replayed([i,i,999999]); self.assertEqual(s.pending_count(),0)
class TestSchedulerProperties(unittest.TestCase):
    def test_cross_midnight_prep(self):
        classes=[{'date':'2026-12-11','start':'00:10','course':'夜课'}]; prepared=set()
        due=check_due(classes,datetime(2026,12,10,23,55),20,prepared); self.assertEqual(len(due),1)
        self.assertEqual(check_due(classes,datetime(2026,12,11,0,5),20,prepared),[])
    def test_multiple_classes_same_window(self):
        classes=[{'date':'2026-12-10','start':'08:00','course':c} for c in 'ABC']; prepared=set()
        self.assertEqual(len(check_due(classes,datetime(2026,12,10,7,45),20,prepared)),3)
    def test_repeated_calls_no_duplicate(self):
        classes=[{'date':'2026-12-10','start':'08:00','course':'A'}]; prepared=set(); total=0
        for m in range(40,60): total+=len(check_due(classes,datetime(2026,12,10,7,m),20,prepared))
        self.assertEqual(total,1)
    def test_same_course_different_days_both_due(self):
        classes=[{'date':d,'start':'08:00','course':'A'} for d in ('2026-12-10','2026-12-11')]; prepared=set()
        self.assertEqual(len(check_due(classes,datetime(2026,12,10,7,45),20,prepared)),1)
        self.assertEqual(len(check_due(classes,datetime(2026,12,11,7,45),20,prepared)),1)
    def test_zero_prep_never_due_before_start(self):
        classes=[{'date':'2026-12-10','start':'08:00','course':'A'}]
        self.assertEqual(check_due(classes,datetime(2026,12,10,7,59),0,set()),[])
class TestFocusAttendanceProperties(unittest.TestCase):
    def test_focus_score_monotonic_in_changes(self):
        scores=[]
        for changes in range(12):
            f=FocusSim(); occ=[10]*12
            for i in range(changes): occ[i+1]=11 if occ[i]==10 else 10
            ev=None
            for x in occ: ev=f.tick(x)
            scores.append(ev['focus_score'])
        self.assertEqual(scores,sorted(scores,reverse=True))
    def test_focus_random_scores_bounded(self):
        rng=random.Random(3); f=FocusSim(); events=[]
        for i in range(1200):
            ev=f.tick(rng.randint(0,35))
            if ev: events.append(ev)
        self.assertEqual(len(events),100); self.assertTrue(all(0.60<=e['focus_score']<=1.0 for e in events))
    def test_attendance_events_bounded_many(self):
        rng=random.Random(4)
        for _ in range(1000):
            e=make_event(rng); self.assertIn(e['student_label'],SAMPLES)
            self.assertTrue(0.85<=e['confidence']<=0.98); self.assertIn(e['result'],('matched','failed'))
    def test_attendance_throttle_across_classes(self):
        class Fake:
            def __init__(self): self.sent=[]
            def publish(self,t,p): self.sent.append(p); return True
        fake=Fake(); classes=[{'date':'2026-12-10','start':'08:00','course':c} for c in 'AB']
        sim=AttendanceSimulator(fake,classes); base=datetime(2026,12,10,8,0)
        outs=[sim.tick(base+timedelta(seconds=10*i)) for i in range(31)]
        self.assertEqual(sum(x is not None for x in outs),10)  # 0..270s 每30s，300s已出窗口
if __name__=='__main__': unittest.main()
