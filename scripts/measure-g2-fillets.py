"""Compare the six measured Fusion G2 blocks with a released SolidCraft CLI."""
import json, math, subprocess, sys
from pathlib import Path
out=Path('.lane/g2'); out.mkdir(exist_ok=True)
cli=sys.argv[1]
print('variant,R,angle,length,removed_mm3,relative_error,faces,setback1_mm,setback2_mm')
for v,(r,a,l,fusion) in enumerate([(2,90,20,13.459),(5,90,20,84.121),(2,120,20,2.937),(5,120,20,18.360),(2,90,40,26.919),(5,120,40,36.720)],1):
 # Extruded trapezoid: the upper right corner has interior angle a.
 pts=[[0,0],[30-20/math.tan(math.radians(a)),0],[30,20],[0,20]]
 cmds=[dict(command='sketch.create',params=dict(name='Block',plane='XY'))]
 for i in range(4): cmds.append(dict(command='sketch.line',params=dict(points=[pts[i],pts[(i+1)%4]],ids=[f'l{i+1}'])))
 cmds += [dict(command='sketch.finish',params={}),dict(command='solid.extrude',params=dict(distance=l)),dict(command='inspect.measure',params={}),dict(command='solid.fillet',params=dict(edges=[[30,20,l/2]],radius=r,type='curvature')),dict(command='inspect.measure',params={}),dict(command='model.edges',params=dict(body='Body1')),dict(command='model.faces',params=dict(body='Body1'))]
 source=out/f'{v}.json'; result=out/f'{v}.results.json'; source.write_text(json.dumps(dict(commands=cmds)))
 with (out/f'{v}.log').open('w') as log: subprocess.run([cli,'run',str(source),'--results','--json-out',str(result)],stdout=log,stderr=log,check=True)
 x=json.loads(result.read_text()); before=x[-5]['bodies'][0]; after=x[-3]['bodies'][0]
 removed=before['volume_mm3']-after['volume_mm3']
 setbacks=[]
 for side in ('l2','l3'):
  edge=next(e for e in x[-2]['edges'] if e['name'].startswith(f'F2:side:{side}|F3:blend'))
  setbacks.append(math.dist(edge['mid'][:2],[30,20]))
 expected=r*math.tan(math.radians((180-a)/2))
 assert before['kernel']['faces']==6 and after['kernel']['faces']==7
 assert after['closed']
 assert all(abs(d-expected)<1e-7 for d in setbacks)
 print(','.join(str(n) for n in (v,r,a,l,removed,abs(removed/fusion-1),after['kernel']['faces'],*setbacks)),flush=True)
