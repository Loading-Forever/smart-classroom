"""部署配置静态测试（本机无 Docker，不冒充实机 build/up）。"""
import os, re, subprocess, unittest
import yaml
REPO=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
def read(p): return open(os.path.join(REPO,p),encoding='utf-8').read()
class TestCompose(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.c=yaml.safe_load(read('docker-compose.yml')); cls.s=cls.c['services']
    def test_five_services(self): self.assertEqual(set(self.s),{'mysql','emqx','backend','gateway','frontend'})
    def test_only_frontend_publishes_port_80(self):
        published={n:svc.get('ports') for n,svc in self.s.items() if svc.get('ports')}
        self.assertEqual(published,{'frontend':['80:8080']})
    def test_internal_backend_network(self): self.assertTrue(self.c['networks']['backend_net']['internal'])
    def test_frontend_not_on_backend_network(self): self.assertEqual(self.s['frontend']['networks'],['frontend_net'])
    def test_mysql_emqx_not_on_frontend_network(self):
        self.assertEqual(self.s['mysql']['networks'],['backend_net']); self.assertEqual(self.s['emqx']['networks'],['backend_net'])
    def test_required_env_vars(self):
        text=read('docker-compose.yml')
        for v in ('MYSQL_ROOT_PASSWORD','MYSQL_PASSWORD','EMQX_DASHBOARD_PASSWORD'):
            self.assertIn('${'+v+':?',text)
    def test_no_literal_passwords_in_compose(self):
        text=read('docker-compose.yml')
        for line in text.splitlines():
            if 'PASSWORD' in line and ':' in line: self.assertTrue('${' in line or '$$' in line,line)
    def test_healthchecks_all_services(self):
        for n,svc in self.s.items(): self.assertIn('healthcheck',svc,n)
    def test_named_volumes(self):
        self.assertEqual(set(self.c['volumes']),{'mysql-data','emqx-data','emqx-log','gateway-data'})
    def test_backend_depends_healthy_mysql_emqx(self):
        d=self.s['backend']['depends_on']; self.assertEqual(d['mysql']['condition'],'service_healthy'); self.assertEqual(d['emqx']['condition'],'service_healthy')
    def test_gateway_depends_emqx_and_backend_healthy(self):
        d=self.s['gateway']['depends_on']; self.assertEqual(set(d),{'emqx','backend'}); self.assertEqual(d['backend']['condition'],'service_healthy')
    def test_memory_limits_present_and_bounded(self):
        total=0
        for svc in self.s.values():
            v=str(svc['mem_limit']).lower(); total+=int(v[:-1])*(1024 if v.endswith('g') else 1)
        self.assertLessEqual(total,3072)
    def test_restart_policy(self):
        for svc in self.s.values(): self.assertEqual(svc['restart'],'unless-stopped')
    def test_backend_readonly_and_cap_drop(self):
        self.assertTrue(self.s['backend']['read_only']); self.assertIn('ALL',self.s['backend']['cap_drop'])
    def test_database_url_uses_service_name(self):
        self.assertIn('@mysql:3306/',self.s['backend']['environment']['DATABASE_URL'])
    def test_mqtt_uses_service_name(self):
        self.assertEqual(self.s['backend']['environment']['MQTT_HOST'],'emqx'); self.assertEqual(self.s['gateway']['environment']['MQTT_HOST'],'emqx')
class TestDockerfilesNginxEnv(unittest.TestCase):
    def test_backend_nonroot_and_single_worker(self):
        t=read('Dockerfile.backend'); self.assertIn('USER appuser',t); self.assertIn('"--workers", "1"',t)
    def test_gateway_nonroot_entry(self):
        t=read('Dockerfile.gateway'); self.assertIn('USER appuser',t); self.assertIn('gateway.main',t)
    def test_frontend_multistage_unprivileged(self):
        t=read('Dockerfile.frontend'); self.assertIn('AS build',t); self.assertIn('nginx-unprivileged',t); self.assertIn('npm ci',t)
    def test_dockerfile_copy_sources_exist(self):
        for df in ('Dockerfile.backend','Dockerfile.gateway','Dockerfile.frontend'):
            for line in read(df).splitlines():
                if line.startswith('COPY ') and '--from=' not in line:
                    src=line.split()[1]
                    if src.endswith('/'): src=src.rstrip('/')
                    self.assertTrue(os.path.exists(os.path.join(REPO,src)),(df,src))
    def test_nginx_api_proxy(self):
        t=read('deploy/nginx.conf'); self.assertIn('location /api/',t); self.assertIn('backend:8000',t)
    def test_nginx_spa_fallback(self): self.assertIn('try_files $uri $uri/ /index.html',read('deploy/nginx.conf'))
    def test_nginx_healthz_and_hidden_deny(self):
        t=read('deploy/nginx.conf'); self.assertIn('location = /healthz',t); self.assertIn('deny all',t)
    def test_nginx_listens_unprivileged_8080(self): self.assertIn('listen       8080',read('deploy/nginx.conf'))
    def test_env_example_placeholders_only(self):
        for line in read('.env.example').splitlines():
            if '=' in line and not line.startswith('#'): self.assertRegex(line,r'(?i)change|placeholder|example|请|填|replace')
    def test_env_ignored_and_untracked(self):
        self.assertIn('.env',read('.gitignore').splitlines())
        out=subprocess.run(['git','ls-files','.env'],cwd=REPO,capture_output=True,text=True).stdout.strip(); self.assertEqual(out,'')
    def test_dockerignore_excludes_secrets_and_dbs(self):
        t=read('.dockerignore'); self.assertIn('.env',t); self.assertIn('**/*.db',t); self.assertIn('node_modules',t)
    def test_no_tracked_db_or_env(self):
        out=subprocess.run(['git','ls-files'],cwd=REPO,capture_output=True,text=True).stdout.splitlines()
        bad=[p for p in out if p=='.env' or p.endswith('.db')]; self.assertEqual(bad,[])
if __name__=='__main__': unittest.main()
