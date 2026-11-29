"""Exercise all 40 local tools via installed MCP stdio using synthetic fixtures.

Requires an already-installed package, Blender, and optional neural-depth/ffmpeg
components. Does not install software, call cloud tools, launch slicers, create
checkpoints, or open the user's scene. Missing optional dependencies are reported
as errors/skips, never silently installed. Run with --report-dir PATH.
Reuses existing integration assertions; schema validation also runs via MCP.
"""
import argparse,base64,hashlib,importlib.util,json,os,queue,shutil,subprocess,sys,tempfile,threading,time,unittest
from pathlib import Path
from hi3d_studio_mcp.protocol import MultimodalResult,ImageAttachment
from PIL import Image,ImageDraw
REPO=Path(__file__).resolve().parents[1]
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--report-dir',type=Path,required=True,help='Directory for evidence and synthetic preview PNGs')
HERE=parser.parse_args().report_dir.resolve()
HERE.mkdir(parents=True,exist_ok=True)
record={'calls':[],'tests':[],'paid_calls':0,'mode':'installed MCP stdio; isolated synthetic Blender workspace'}
def save():
 (HERE/'local-result.json').write_text(json.dumps(record,indent=2))
localnames={'depth_setup','image_to_relief','split_model','multicolor_model','retopology','image_to_embroidery','convert_mesh','send_to_slicer'}
if sys.flags.optimize:
 raise RuntimeError('Run without -O: this integration suite requires assertions')
env=os.environ.copy()
env['HF_HUB_OFFLINE']='1'
env['TRANSFORMERS_OFFLINE']='1'
record['neural_policy']='Existing cached weights only; setup is blocked in the child process'

for k in ['PYTHONPATH','HI3D_OUT_DIR','HI3D_STATE_DIR','HI3D_SESSION_BLEND']:env.pop(k,None)
ws=Path(tempfile.mkdtemp(prefix='hi3d-all60-local-'))
child_code = """import runpy,sys
from hi3d_studio_mcp.depth_neural import NeuralDepthEngine
from hi3d_studio_mcp.protocol import ToolError
def deny_setup(*args, **kwargs):
    raise ToolError('Integration policy: installing neural components is prohibited')
NeuralDepthEngine.setup = deny_setup
sys.argv = ['hi3d-studio-mcp', '--workspace', sys.argv[1]]
runpy.run_module('hi3d_studio_mcp', run_name='__main__')
"""
p=subprocess.Popen([sys.executable,'-I','-c',child_code,str(ws)],cwd=ws,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,bufsize=1)
q=queue.Queue()
def read():
 for ln in p.stdout:q.put(ln)
 q.put(None)
def err():
 for ln in p.stderr:pass
threading.Thread(target=read,daemon=True).start();threading.Thread(target=err,daemon=True).start()
seq=0
current_test='initialization'
def rpc(method,params):
 global seq
 seq+=1;p.stdin.write(json.dumps({'jsonrpc':'2.0','id':seq,'method':method,'params':params})+'\n');p.stdin.flush()
 while True:
  line=q.get(timeout=600);assert line is not None,'MCP exited';r=json.loads(line)
  if 'id' not in r:continue
  assert r['id']==seq and 'error' not in r,r
  return r['result']
def tool(name,args=None):
 assert name.startswith('blender_') or name in localnames,name
 args=dict(args or {})
 if name=='depth_setup':assert args.get('status_only') is True
 if name=='send_to_slicer':assert args.get('list_only') is True
 if name=='blender_checkpoint':assert args.get('action')=='list','No backup creation'
 if name=='blender_run_script':
  args['code']=args['code'].replace('bpy.ops.wm.read_factory_settings(use_empty=True)', 'bpy.ops.wm.read_factory_settings(use_empty=True)\nbpy.context.preferences.filepaths.save_version=0')
 start=time.monotonic();res=rpc('tools/call',{'name':name,'arguments':args})
 texts=[x['text'] for x in res.get('content',[]) if x['type']=='text'];imgs=[x for x in res.get('content',[]) if x['type']=='image']
 try:data=json.loads(texts[0])
 except (ValueError,IndexError):data=texts
 record['calls'].append({'tool':name,'test':current_test,'arguments':args,'seconds':round(time.monotonic()-start,2),'isError':res.get('isError',False),'result':data,'image_count':len(imgs)})
 if imgs:
  imagepath=HERE/(name+'.png');imagepath.write_bytes(base64.b64decode(imgs[0]['data']))
  with Image.open(imagepath) as im:im.verify()
 save();print(json.dumps({'tool':name,'error':res.get('isError',False),'seconds':record['calls'][-1]['seconds']}),flush=True)
 assert not res.get('isError'),texts
 return MultimodalResult(data,[ImageAttachment(x['data'],x['mimeType']) for x in imgs]) if imgs else data
try:
 init=rpc('initialize',{'protocolVersion':'2024-11-05','capabilities':{},'clientInfo':{'name':'all-60-local','version':'1'}})
 from hi3d_studio_mcp import __version__
 assert init['serverInfo']['version']==__version__;record['server']=init['serverInfo']
 p.stdin.write(json.dumps({'jsonrpc':'2.0','method':'notifications/initialized'})+'\n');p.stdin.flush()
 catalog=rpc('tools/list',{})['tools'];assert len(catalog)==60
 record['catalog']=[t['name'] for t in catalog];record['local_expected']=[t['name'] for t in catalog if t['name'].startswith('blender_') or t['name'] in localnames];assert len(record['local_expected'])==40
 (HERE/'catalog.json').write_text(json.dumps(catalog,indent=2));save()
 classes=[]
 for name,classname in [('integration_blender_e2e','BlenderStudioE2ETests'),('integration_remaining_handlers','RemainingHandlers')]:
  spec=importlib.util.spec_from_file_location(name,REPO/'tests'/(name+'.py'));mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod);cls=getattr(mod,classname)
  cls.ws=ws;cls.root=ws
  cls.setUpClass=classmethod(lambda cls:None);cls.tearDownClass=classmethod(lambda cls:None)
  cls.call_tool=lambda self,name,args=None:tool(name,args)
  cls.call=lambda self,name,**args:tool(name,args)
  classes.append(cls)
 def center_case(self):
  tool('blender_run_script',{'code':"bpy.ops.wm.read_factory_settings(use_empty=True)\nbpy.ops.mesh.primitive_cube_add(size=.04,location=(.05,-.03,.12))\nresult=True"})
  tool('blender_center',{'center':True,'floor':True,'origin':'bottom'})
  a=tool('blender_inspect');self.assertAlmostEqual(a['bounds']['min'][2],0,places=3)
  tool('blender_checkpoint',{'action':'list'})
  tool('blender_scale_to_size',{'size_mm':120});a=tool('blender_inspect');self.assertAlmostEqual(a['objects'][0]['dimensions_mm'][0],120,delta=.5)
  a=tool('blender_add_base',{'shape':'beveled_circle','height_mm':6,'margin_mm':5});self.assertEqual(a['base'],'Pedestal_Base')
 classes[0].test_03_center_origin_bottom_checkpoint_and_base=center_case
 delattr(classes[0],'test_07_stdio_mcp_subprocess_handshake') # Covered by this entire fresh installed-MCP session.
 suite=unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromTestCase(cls) for cls in classes)
 class Results(unittest.TextTestResult):
  def startTest(self,t):
   global current_test
   current_test=t.id();super().startTest(t)
  def addSuccess(self,t):record['tests'].append({'test':t.id(),'result':'pass'});save();super().addSuccess(t)
  def addFailure(self,t,e):record['tests'].append({'test':t.id(),'result':'fail','error':str(e[1])});save();super().addFailure(t,e)
  def addError(self,t,e):record['tests'].append({'test':t.id(),'result':'error','error':str(e[1])});save();super().addError(t,e)
  def addSkip(self,t,reason):record['tests'].append({'test':t.id(),'result':'skip','reason':reason});save();super().addSkip(t,reason)
 result=unittest.TextTestRunner(verbosity=2,resultclass=Results).run(suite)
 current_test='additional_embroidery'
 fixture=ws/'embroidery.png';im=Image.new('RGB',(64,64),'white');ImageDraw.Draw(im).ellipse((10,10,54,54),fill='blue');im.save(fixture)
 embroidery=tool('image_to_embroidery',{'image':str(fixture),'width_mm':30,'color_count':2,'density':'low','out':str(ws/'embroidery'),'name':'synthetic'})
 dsts=list((ws/'embroidery').glob('*.dst'));assert dsts and all(x.stat().st_size>512 for x in dsts)
 record['embroidery_dst_valid']=all(x.read_bytes()[:3]==b'LA:' for x in dsts)
 assert record['embroidery_dst_valid'], 'DST header is invalid'
 record['artifacts']=[{'path':str(x.relative_to(ws)),'bytes':x.stat().st_size,'sha256':hashlib.sha256(x.read_bytes()).hexdigest()} for x in ws.rglob('*') if x.is_file() and x.suffix.lower() in ('.png','.glb','.3mf','.stl','.dst','.mp4')]
 record['tests_successful']=result.wasSuccessful();record['unique_local_called']=sorted({x['tool'] for x in record['calls']});record['missing_local']=sorted(set(record['local_expected'])-set(record['unique_local_called']));save()
 assert not record['missing_local'],record['missing_local']
 assert result.wasSuccessful(),'Inspect individual failing test evidence'
finally:
 p.stdin.close()
 try:p.wait(timeout=30)
 except subprocess.TimeoutExpired:p.terminate();p.wait(timeout=15)
 p.stdout.close();p.stderr.close()
 record['isolated_workspace_removed']=False;save()
 shutil.rmtree(ws)
 record['isolated_workspace_removed']=not ws.exists();save()
 print(json.dumps({'unique_local':len({x['tool'] for x in record['calls']}),'tests':record['tests'],'isolated_workspace_removed':record['isolated_workspace_removed']}),flush=True)
