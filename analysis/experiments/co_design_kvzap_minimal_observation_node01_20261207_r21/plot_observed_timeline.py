"""Two preselected central cases, using only observed Nsight intervals."""
import json
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Patch

base=Path(__file__).resolve().parent
fig,axes=plt.subplots(2,1,figsize=(12.5,6.5),layout='constrained')
colors={'post':'#4477aa','post_prepare':'#99bbdd','ffn_host':'#7755aa','branch':'#dd8800','ffn_gpu':'#228866'}
for ax,variant,title in zip(axes,('post_aux_graph','post_aux_after_ffn_graph'),('Auxiliary MLP Graph','FFN first + auxiliary MLP Graph')):
 path=next((base/'received'/f'g1_{variant}_trace').glob('*measured*/launch_analysis.json'))
 c=next(c for c in json.loads(path.read_text())['cases'] if c['layer']==17 and c['call']==129)
 hosts=[s for s in c['host_scopes'] if s['stage'] in ('post','post_prepare','ffn')]
 origin=min(s['start_ns'] for s in hosts)
 for h in hosts:
  y=3 if h['stage']!='ffn' else 2
  color=colors[h['stage']] if h['stage']!='ffn' else colors['ffn_host']
  ax.broken_barh([((h['start_ns']-origin)/1000,(h['end_ns']-h['start_ns'])/1000)],(y-.24,.48),facecolors=color,alpha=.65)
  ax.text((h['start_ns']+h['end_ns']-2*origin)/2000,y,h['stage'].replace('_',' '),ha='center',va='center',fontsize=8,color='white')
 for y,kind in ((1,'branch'),(0,'ffn')):
  for k in c[kind]['kernels']:
   ax.broken_barh([((k['start_ns']-origin)/1000,k['duration_us'])],(y-.24,.48),facecolors=colors['branch' if kind=='branch' else 'ffn_gpu'])
 overlap=c['relations']['captured_branch_overlap_ffn_kernel_us']
 ax.set_title(f'{title}: actual kernel overlap {overlap:.3f} us',loc='left',fontsize=11)
 ax.set_yticks([0,1,2,3],['GPU: FFN','GPU: Predictor + Mature','Host: FFN submission','Host: frontend'])
 ax.set_ylim(-.6,3.7);ax.set_xlim(left=-10);ax.set_xlabel('Microseconds since frontend preparation started (each panel has its own origin)')
 ax.grid(axis='x',alpha=.2);ax.set_axisbelow(True)
 ax.spines[['top','right']].set_visible(False)
fig.suptitle('r21 Trace, group 1 / layer 17 / post 129\nHost spans and individual GPU activities; not ordinary latency\nSelected activities only: gaps may contain other work',fontsize=12)
limit=max(ax.get_xlim()[1] for ax in axes)
for ax in axes: ax.set_xlim(-10,limit)
fig.savefig(base/'observed_timeline.png',dpi=170)
fig.savefig(base/'observed_timeline.svg')
print(base/'observed_timeline.png')
