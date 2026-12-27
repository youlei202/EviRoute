"""Portable, offline results explorer. All table values come from the frozen CSV files."""
import csv, json, sys
from pathlib import Path
from analyze import HERE

def project(folder):
    def data(name,keys):
        result=[]
        for row in csv.DictReader((folder/(name+'.csv')).open()):
            result.append({k:row[k] for k in keys.split()})
        return result
    key='panel model task subset '
    return dict(
        summary=data('summary',key+'arm n hit wrong no_output unknown accuracy delivered mean_sql mean_tokens equal_sql equal_db'),
        contrasts=data('contrasts',key+'arm base gain loss gain_dbs loss_dbs pp lo hi lo9875 hi9875'),
        raw=data('raw','panel model n verified pool mix split agree strict_wrong missing alert'),
        fit=data('suitability','panel model task n dbs trigger trigger_dbs sample joint only_sample only_joint only_sample_dbs only_joint_dbs selective recovered broken match'),
        retained=data('retained','panel model task check n dbs trigger trigger_dbs only_sample only_joint only_sample_dbs only_joint_dbs match'),
        effects=data('retained_contrasts','panel model check arm base n pp lo hi'),
        db=data('bydb','panel model db n alerts safe_profile safe_joint selective joint_only sample_only'))

def build(folder,dest):
    html=(HERE/'template.html').read_text()
    dest.write_text(html.replace('__RECEIPTS__',json.dumps(project(folder),separators=(',',':')).replace('<','\\u003c')))
if __name__=='__main__':build(HERE/'analysis',HERE/'index.html')
