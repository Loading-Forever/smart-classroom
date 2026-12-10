"""前端可运行逻辑测试（Node 执行 api.js）+ 路由/菜单静态契约。"""
import json, os, re, subprocess, tempfile, unittest
REPO=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def read(p): return open(os.path.join(REPO,p),encoding='utf-8').read()
class TestFrontendLogic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.mkdtemp()
        script=r'''
const store=new Map();
global.localStorage={getItem:k=>store.has(k)?store.get(k):null,setItem:(k,v)=>store.set(k,String(v)),removeItem:k=>store.delete(k)};
let fetchImpl=null,lastReq=null;
global.fetch=async(url,opts)=>{lastReq={url,opts};return fetchImpl(url,opts)};
const api=await import(process.argv[2]);
const out={};
out.emptyUser=api.getUser(); out.emptyRole=api.currentRole();
api.saveAuth({token:'t1',role:'teacher',username:'teacher'});
out.token=api.getToken(); out.user=api.getUser(); out.canOperate=api.canOperate(); out.isAdmin=api.isAdmin();
store.set('sc_user','{bad json'); out.corruptUser=api.getUser();
api.saveAuth({token:'t2',role:'student',username:'student'}); out.studentOperate=api.canOperate();
api.saveAuth({token:'t3',role:'admin',username:'admin'}); out.admin=api.isAdmin();
fetchImpl=async()=>({status:200,json:async()=>({code:0,msg:'ok',data:{x:1}})});
out.envelope=await api.get('/api/devices',{a:1,b:'',c:null,d:undefined,e:'中 文'});
out.url=lastReq.url; out.auth=lastReq.opts.headers.Authorization;
fetchImpl=async()=>({status:200,json:async()=>({code:403,msg:'无权限',data:null})});
try{await api.post('/api/control',{device:'light'});out.errorCode='none'}catch(e){out.errorCode=e.message}
fetchImpl=async()=>({status:500,json:async()=>{throw new Error('no')}});
try{await api.get('/api/health');out.nonJson='none'}catch(e){out.nonJson=e.message}
fetchImpl=async()=>{throw new Error('down')};
try{await api.get('/api/health');out.network='none'}catch(e){out.network=e.message}
fetchImpl=async()=>({status:200,json:async()=>[1,2]});
out.rawArray=await api.get('/x');
out.asArray=[api.asArray([1]),api.asArray({items:[2]}),api.asArray({records:[3]}),api.asArray({data:[4]}),api.asArray({list:[5]}),api.asArray({results:[6]}),api.asArray(null),api.asArray({x:1})];
api.clearAuth(); out.cleared=[api.getToken(),api.getUser()];
console.log(JSON.stringify(out));
'''
        path=os.path.join(cls.tmp,'run.mjs'); open(path,'w').write(script)
        api_url='file://'+os.path.join(REPO,'frontend/src/api.js')
        r=subprocess.run(['node',path,api_url],capture_output=True,text=True,timeout=30)
        if r.returncode: raise RuntimeError(r.stderr)
        cls.out=json.loads(r.stdout.strip().splitlines()[-1])
    def test_empty_auth(self): self.assertEqual((self.out['emptyUser'],self.out['emptyRole']),(None,''))
    def test_save_auth_roundtrip(self): self.assertEqual(self.out['token'],'t1'); self.assertEqual(self.out['user']['role'],'teacher')
    def test_teacher_can_operate_not_admin(self): self.assertTrue(self.out['canOperate']); self.assertFalse(self.out['isAdmin'])
    def test_corrupt_user_json_safe(self): self.assertIsNone(self.out['corruptUser'])
    def test_student_cannot_operate(self): self.assertFalse(self.out['studentOperate'])
    def test_admin_flag(self): self.assertTrue(self.out['admin'])
    def test_envelope_unwrap(self): self.assertEqual(self.out['envelope'],{'x':1})
    def test_params_skip_empty_and_encode(self): self.assertIn('a=1',self.out['url']); self.assertNotIn('b=',self.out['url']); self.assertIn('%E4%B8%AD',self.out['url'])
    def test_auth_header_sent(self): self.assertEqual(self.out['auth'],'Bearer t3')
    def test_envelope_error_throws_msg(self): self.assertEqual(self.out['errorCode'],'无权限')
    def test_non_json_error(self): self.assertIn('非 JSON',self.out['nonJson'])
    def test_network_error(self): self.assertIn('后端未启动或不可达',self.out['network'])
    def test_raw_array_passthrough(self): self.assertEqual(self.out['rawArray'],[1,2])
    def test_as_array_variants(self): self.assertEqual(self.out['asArray'],[[1],[2],[3],[4],[5],[6],[],[]])
    def test_clear_auth(self): self.assertEqual(self.out['cleared'],[None,None])
class TestFrontendStaticContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.router=read('frontend/src/router/index.js'); cls.app=read('frontend/src/App.vue'); cls.api=read('frontend/src/api.js'); cls.dashboard=read('frontend/src/views/Dashboard.vue'); cls.adjust=read('frontend/src/components/SensorAdjust.vue')
    def test_routes_all_present(self):
        for p in ("'/login'","'/'","'/devices'","'/rules'","'/alarms'","'/attendance'"): self.assertIn(p,self.router)
    def test_student_only_dashboard_route(self):
        self.assertIn("roles: ['admin', 'teacher', 'student']",self.router)
        self.assertEqual(self.router.count("roles: ['admin', 'teacher']"),3)
    def test_rules_admin_only_route(self): self.assertIn("path: '/rules'",self.router); self.assertIn("roles: ['admin']",self.router)
    def test_guard_redirects_unauthenticated(self): self.assertIn("to.meta.auth && !getToken()",self.router); self.assertIn("path: '/login'",self.router)
    def test_guard_blocks_wrong_role_direct_url(self): self.assertIn('to.meta.roles.includes(u.role)',self.router)
    def test_menu_hides_student_pages(self): self.assertEqual(self.app.count("role !== 'student'"),3)
    def test_menu_rules_admin_only(self): self.assertIn('to="/rules" v-if="role === \'admin\'"',self.app)
    def test_api_uses_same_origin_relative_paths(self): self.assertNotIn('http://127.0.0.1:8000',self.api); self.assertNotIn('https://',self.api)
    def test_views_exist(self):
        for v in ('Login','Dashboard','Devices','Rules','Alarms','Attendance'):
            self.assertTrue(os.path.exists(os.path.join(REPO,f'frontend/src/views/{v}.vue')))
    def test_package_build_script(self):
        pkg=json.loads(read('frontend/package.json')); self.assertEqual(pkg['scripts']['build'],'vite build')

class TestSensorAdjustContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dashboard=read('frontend/src/views/Dashboard.vue')
        cls.adjust=read('frontend/src/components/SensorAdjust.vue')
    def test_adjust_posts_to_backend_override(self):
        self.assertIn("/api/sensor/override",self.adjust)
        self.assertIn("确定",self.adjust); self.assertIn("取消",self.adjust)
        self.assertIn("恢复自动",self.adjust)
    def test_all_metrics_have_adjust_controls(self):
        for metric in ('temperature','humidity','light','co2','occupancy','smoke'):
            self.assertIn(f'metric="{metric}"',self.dashboard)
        self.assertGreaterEqual(self.dashboard.count('<SensorAdjust'),12)
    def test_adjust_only_for_operators(self):
        self.assertNotIn('<SensorAdjust metric',self.dashboard)
        self.assertEqual(self.dashboard.count('<SensorAdjust v-if="canControl"'),12)
    def test_smoke_uses_switch_actions(self):
        self.assertIn('触发烟雾',self.adjust); self.assertIn('烟雾正常',self.adjust)

if __name__=='__main__': unittest.main()
