"""Count declared sketch entities in recipes with the historical profile warning.

Usage: python3 scripts/count-profile-curve-recipes.py TSV FUSION_FIXTURE_JOB
Counts describe recipe declarations, not observed Fusion runtime curve types.
"""
import sys
import ast,csv,json,collections
rows=list(csv.DictReader(open(sys.argv[1]),delimiter='\t'))
affected={r['recipe'] for r in rows if 'a profile uses a curve' in str(r)}
tree=ast.parse(open(sys.argv[2]).read())
node=next(n for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='RECIPES' for t in n.targets))
recipes=json.loads(ast.literal_eval(node.value.args[0]))
counts=collections.Counter(); bykind=collections.defaultdict(set)
def walk(x,rid):
 if isinstance(x,dict):
  if 'entities' in x:
   for e in x['entities']:
    if isinstance(e,dict):
     counts[e.get('type','unknown')]+=1; bykind[e.get('type','unknown')].add(rid)
  for v in x.values(): walk(v,rid)
 elif isinstance(x,list):
  for v in x:walk(v,rid)
for r in recipes:
 if r['id'] in affected: walk(r,r['id'])
print('affected',len(affected),'matched',len(affected & {r['id'] for r in recipes}))
for k,n in counts.most_common():print(k,n,len(bykind[k]))
