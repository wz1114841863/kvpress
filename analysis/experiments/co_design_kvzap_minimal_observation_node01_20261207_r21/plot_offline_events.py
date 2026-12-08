"""Render exported T activities; blanks are not asserted to be GPU idle."""
import csv
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Patch

OUT=Path(__file__).resolve().parent/'offline_events_20261208'
cases=json.loads((OUT/'cases.json').read_text())
events=[json.loads(s) for s in (OUT/'events.jsonl').read_text().splitlines()]
host=[json.loads(s) for s in (OUT/'host.jsonl').read_text().splitlines()]
variants=['fixed','fixed_graph','post_aux_deferred','post_aux_after_ffn','post_aux_graph','post_aux_after_ffn_graph']
labels=['fixed','fixed + Graph','deferred','FFN first','aux Graph','FFN + aux Graph']
colors=dict(o_proj='#3b78b5',ffn='#d29b26',predictor='#ba5843',mature='#7f57b0',post='#9a73ac',post_prepare='#459c98')
representatives=[]
for group in (0,1):
    fig,axes=plt.subplots(6,1,figsize=(13,12),sharex=True,layout='constrained')
    for ax,variant,label in zip(axes,variants,labels):
        case=next(c for c in cases if c['variant']==variant and c['group']==group and c['layer']==17 and c['post_call']==129)
        origin=case['o_proj']['last_end_ns']
        for scope in host:
            if scope['capture']!=case['capture'] or scope['layer']!=17 or scope['execution_call']!=129:continue
            if scope['stage'] not in ('post','post_prepare','ffn'):continue
            ax.broken_barh([((scope['start_ns']-origin)/1000,(scope['end_ns']-scope['start_ns'])/1000)],
                          (2.2,.45),facecolors=colors[scope['stage']],alpha=.65)
        for event in events:
            if case['case_id'] not in event['cases'] or event['execution_call']!=129 or event['scope_layer']!=17:continue
            if event['kind']=='HOST_API' or event['role'] not in ('o_proj','ffn','predictor','mature','post_prepare','post'):continue
            lane=1.2 if event['stream_id']==case['owner_stream'][2] else .2
            color=colors.get(event['role'],'#459c98')
            ax.broken_barh([((event['start_ns']-origin)/1000,(event['end_ns']-event['start_ns'])/1000)],(lane,.45),facecolors=color)
        ready=(max(case['ffn']['last_end_ns'],case['mature']['last_end_ns'])-origin)/1000
        cpu=(max(case['host_ffn_end_ns'],case['host_post_end_ns'])-origin)/1000
        ax.axvline(0,color='0.7',linewidth=.7)
        ax.plot([ready,ready],[.1,1.85],color='#247047',linewidth=1.2)
        ax.plot(cpu,2.85,'v',color='#a32323',markersize=5)
        ax.set_yticks([.42,1.42,2.42],['GPU aux','GPU main','Host'])
        ax.set_ylim(0,3.1);ax.set_xlim(-80,1480);ax.grid(axis='x',alpha=.2)
        ax.set_title(label+f" | actual frontend/FFN overlap {case['branch_ffn_overlap_us']:.3f} us",loc='left',fontsize=10)
        row=dict(case_id=case['case_id'],origin='current o_proj GPU end',host_post_start_us=(case['host_post_start_ns']-origin)/1000,
            host_post_end_us=(case['host_post_end_ns']-origin)/1000,host_ffn_start_us=(case['host_ffn_start_ns']-origin)/1000,
            host_ffn_end_us=(case['host_ffn_end_ns']-origin)/1000,predictor_first_start_us=(case['predictor']['first_start_ns']-origin)/1000,
            mature_end_us=(case['mature']['last_end_ns']-origin)/1000,ffn_end_us=(case['ffn']['last_end_ns']-origin)/1000,
            next_attention_main_start_ms=(case['next_attention_main']['first_start_ns']-origin)/1e6,
            branch_ffn_overlap_us=case['branch_ffn_overlap_us'])
        representatives.append(row)
    axes[-1].set_xlabel('Microseconds relative to this capture\'s current o_proj GPU completion')
    fig.suptitle(f'r21 T observed activities | group {group}, layer 17, post 129\n'
                 'Each row has its own origin. Green: FFN + frontend GPU done; red: both Host scopes returned.\n'
                 'Selected activities only; blank intervals are not proof of idle time. T is perturbed, not ordinary latency.',fontsize=11)
    fig.legend(handles=[Patch(color=colors[k],label=k) for k in ('o_proj','ffn','predictor','mature','post_prepare','post')],
               loc='outside lower center',ncol=6)
    fig.savefig(OUT/f'timeline_group{group}_L17_post129.png',dpi=170)
    fig.savefig(OUT/f'timeline_group{group}_L17_post129.svg')
    plt.close(fig)
with (OUT/'representative_events.csv').open('w',newline='') as f:
    w=csv.DictWriter(f,fieldnames=list(representatives[0]));w.writeheader();w.writerows(representatives)
