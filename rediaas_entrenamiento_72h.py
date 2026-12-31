#!/usr/bin/env python3
"""REDIAAS: prototipo de INVESTIGACIÓN, NO validado para uso clínico.
Entrena regresión logística de primera IAAS confirmada en 72 h, por episodio/día.
No lee servicios externos ni genera puntuaciones individuales ni exporta modelos.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import sys
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (average_precision_score, roc_auc_score, brier_score_loss,
                             confusion_matrix)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

HORIZON = pd.Timedelta(hours=72)
TIME_COLUMNS = ['admission_at', 'index_at', 'discharge_at', 'followup_at',
                'first_iaas_at', 'base_asof_at', 'devices_asof_at', 'pap_asof_at']
FEATURES = ['age_years', 'days_since_admission', 'cvc_present', 'urinary_catheter',
            'mechanical_ventilation', 'pap_adherence']
DEVICE_COLS = ['cvc_present', 'urinary_catheter', 'mechanical_ventilation']
REQUIRED = ['episode_key', *TIME_COLUMNS, 'outcome_confirmed', 'age_years', *DEVICE_COLS, 'pap_adherence']
MIN_EPISODES = {'train': (80, 80), 'validation': (25, 25), 'test': (25, 25)}
# These are technical smoke-test minima; NEVER sufficient proof of clinical validity.


class ContractError(ValueError):
    """Only safe, non-row-level validation messages may reach the report."""


def abort(message: str) -> None:
    raise ContractError(message)


def utc(value):
    v = pd.Timestamp(value)
    if v.tzinfo is None:
        abort('Las fechas de división deben llevar zona horaria explícita.')
    return v.tz_convert('UTC')


def parse_times(df, col):
    s = df[col]
    had = s.notna() & s.astype(str).str.strip().ne('')
    # Explicit timezone required; date-only values cannot establish temporality.
    if (~s[had].astype(str).str.match(r'^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2}|[+-]\d{4})$')).any():
        abort(f'{col}: timestamp ISO 8601 con zona explícita requerido.')
    result = pd.to_datetime(s.where(had), errors='coerce', utc=True, format='mixed')
    if result[had].isna().any():
        abort(f'{col}: fecha inválida.')
    return result


def numeric(df, col, lo, hi, integer=False):
    raw = df[col]
    had = raw.notna() & raw.astype(str).str.strip().ne('')
    out = pd.to_numeric(raw.where(had), errors='coerce')
    invalid = had & (out.isna() | ~np.isfinite(out) | (out < lo) | (out > hi))
    if integer:
        invalid |= had & ((out % 1) != 0)
    if invalid.any():
        abort(f'{col}: fuera del contrato numérico; no se imputan valores inválidos.')
    return out.astype(float)


def build_cohort(raw: pd.DataFrame, train_end, validation_end, test_end):
    """Validación estricta, etiquetas con censura explícita y partición por episodio."""
    if set(raw.columns) != set(REQUIRED) or len(raw.columns) != len(REQUIRED):
        abort('Columnas inesperadas o faltantes. Use exclusivamente el contrato; no nombres/NSS/camas/diagnósticos de texto.')
    if raw.empty:
        abort('Cohorte vacía.')
    cut = [utc(x) for x in (train_end, validation_end, test_end)]
    if not cut[0] < cut[1] < cut[2]:
        abort('Los tres cortes temporales deben estar en orden.')
    df = raw.copy()
    # A random nonidentifying pseudonym, not NSS/expediente. Contract additionally verified by investigator.
    if df.episode_key.isna().any() or (~df.episode_key.astype(str).str.match(r'^[A-Za-z][A-Za-z0-9_-]{11,79}$')).any():
        abort('episode_key requiere seudónimo aleatorio por episodio (12–80 caracteres, inicia con letra).')
    df['episode_key'] = df.episode_key.astype(str)
    for col in TIME_COLUMNS:
        df[col] = parse_times(df, col)
    for col in ['index_at', 'admission_at', 'followup_at']:
        if df[col].isna().any(): abort(f'{col} es obligatorio.')
    if df.duplicated(['episode_key','index_at']).any():
        abort('Índice duplicado dentro de episodio.')
    # One daily decision opportunity in UTC; do not overcount frequent observations.
    if df.assign(index_day=df.index_at.dt.floor('D')).duplicated(['episode_key','index_day']).any():
        abort('Más de una fila diaria por episodio. Cohorte de persona-tiempo requiere una instantánea predefinida.')
    by_episode=df.groupby('episode_key').size()
    if (by_episode>=2).mean() < .5:
        abort('No parece una cohorte longitudinal: menos de la mitad de episodios tiene dos o más instantáneas; revisar cobertura antes de entrenar.')
    ordered=df.sort_values(['episode_key','index_at']).copy()
    ordered['index_day']=ordered.index_at.dt.floor('D')
    gaps=ordered.groupby('episode_key').index_day.diff().dt.days.sub(1).clip(lower=0).fillna(0)
    missing_days=int(gaps.sum())
    if missing_days / (len(df)+missing_days) > .10:
        abort('Más de 10% de instantáneas entre observaciones faltan; revisar continuidad de la cohorte.')
    df['outcome_confirmed'] = numeric(df,'outcome_confirmed',0,1,integer=True)
    if df.outcome_confirmed.isna().any():
        abort('Estado del desenlace desconocido: adjudicar o excluir explícitamente antes de entrenar.')
    fixed = ['admission_at','discharge_at','followup_at','first_iaas_at','outcome_confirmed']
    if (df.groupby('episode_key')[fixed].nunique(dropna=False) > 1).any().any():
        abort('Ingreso, egreso, seguimiento y desenlace deben ser coherentes en todo el episodio.')
    if df[['admission_at','index_at','followup_at']].isna().any().any() or (df.admission_at > df.index_at).any():
        abort('Índice previo al ingreso o fecha obligatoria ausente.')
    if (df.followup_at < df.admission_at).any() or (df.discharge_at.notna() & (df.discharge_at < df.admission_at)).any():
        abort('Fin de seguimiento/egreso previo al ingreso.')
    obs_end = df.followup_at.where(df.discharge_at.isna() | (df.followup_at <= df.discharge_at), df.discharge_at)
    if (df.index_at >= obs_end).any():
        abort('Índice posterior o igual al fin de observación: no es una ventana hospitalaria elegible.')
    is_case = df.outcome_confirmed.eq(1)
    if not is_case.eq(df.first_iaas_at.notna()).all():
        abort('El caso confirmado requiere fecha de inicio y el no caso no puede tener una fecha de IAAS confirmada.')
    if (is_case & ((df.first_iaas_at < df.admission_at) | (df.first_iaas_at > obs_end))).any():
        abort('Inicio confirmado fuera del episodio observado.')
    n_ep = df.drop_duplicates('episode_key').outcome_confirmed.value_counts()
    if not all(n_ep.get(x,0)>0 for x in [0.0,1.0]):
        abort('La base no incluye episodios con y sin IAAS confirmada; case-only no es una cohorte de riesgo.')
    df['age_years'] = numeric(df,'age_years',0,120)
    for col in DEVICE_COLS: df[col] = numeric(df,col,0,1,integer=True)
    df['pap_adherence'] = numeric(df,'pap_adherence',0,1)
    # A measurement must have been available BEFORE the index. Never use a later note.
    for block, ts, inpatient in [(['age_years'],'base_asof_at',False),
                                (DEVICE_COLS,'devices_asof_at',True),
                                (['pap_adherence'],'pap_asof_at',True)]:
        has_values=df[block].notna().any(axis=1)
        if (has_values & (df[ts].isna() | (df[ts] >= df.index_at))).any():
            abort(f'{ts}: valor observado después o al índice, o no fechable. Bloqueado para evitar fuga.')
        if inpatient and (has_values & (df[ts] < df.admission_at)).any():
            abort(f'{ts}: medición del dispositivo/PAP anterior al episodio actual.')
    df['days_since_admission'] = (df.index_at - df.admission_at).dt.total_seconds()/86400
    # Risk set: patients still event-free at landmark; no subsequent-event modeling here.
    eligible = ~is_case | (df.first_iaas_at > df.index_at)
    horizon_end = df.index_at + HORIZON
    y1 = eligible & is_case & (df.first_iaas_at <= horizon_end)
    y0 = eligible & ~y1 & (obs_end >= horizon_end)
    # No outcome status inferred for discharge/death/administrative censoring before horizon.
    df['label'] = np.where(y1,1,np.where(y0,0,np.nan))
    df['split'] = np.where(df.admission_at < cut[0], 'train',
                         np.where(df.admission_at < cut[1], 'validation',
                                  np.where(df.admission_at < cut[2], 'test', 'outside')))
    boundary = df['split'].map({'train':cut[0], 'validation':cut[1], 'test':cut[2]})
    # Purge all windows crossing a partition boundary, even known positives.
    # Entire episode stays in its admission-cohort split; later rows never leak into another.
    keep = df.label.notna() & (horizon_end <= boundary)
    split = df.loc[keep].copy(); split['label']=split.label.astype(int)
    audit = {'input_episodes': int(df.episode_key.nunique()), 'input_patient_days': len(df),
             'episodes_with_multiple_snapshots':int((by_episode>=2).sum()),
             'missing_daily_snapshots_between_observations':missing_days,
             'post_event_or_prevalent_patient_days_excluded':int((~eligible).sum()),
             'incomplete_72h_patient_days_censored':int((eligible & df.label.isna()).sum()),
             'temporal_purge_or_outside_patient_days':int((df.label.notna() & ~keep).sum()),
             'eligible_evaluated_patient_days':len(split)}
    assert split.groupby('episode_key').split.nunique().max() <= 1 if not split.empty else True
    return split, audit


def fit_baseline(data, threshold, min_episodes=MIN_EPISODES):
    """No threshold tuning, no calibration fit using holdout, no individual output."""
    if not 0 < threshold < 1:
        abort('Umbral preespecificado debe estar estrictamente entre 0 y 1.')
    parts={split:data.loc[data.split.eq(split)].copy() for split in min_episodes}
    for part,d in parts.items():
        events=d.loc[d.label.eq(1),'episode_key'].nunique()
        noncases=d.loc[d.outcome_confirmed.eq(0) & d.label.eq(0),'episode_key'].nunique()
        need_event,need_noncase=min_episodes[part]
        if events < need_event or noncases < need_noncase or d.label.nunique()!=2:
            abort(f'Cohorte insuficiente en {part}: mínimo técnico {need_event} episodios con ventana-evento y {need_noncase} episodios sin IAAS. No se entrenó.')
    # PAP or another feature may be uniformly absent: omit rather than infer missing as no exposure.
    train=parts['train']; active=[c for c in FEATURES if train[c].notna().any()]
    if len(active)<2 or 'days_since_admission' not in active:
        abort('No hay suficientes características preíndice medidas para entrenar.')
    # All imputation/scaling is fit on training only; no identifiers or future outcomes in X.
    pipeline=Pipeline([('prepare',ColumnTransformer([('numeric',Pipeline([
        ('impute',SimpleImputer(strategy='median',add_indicator=True)),
        ('scale',StandardScaler())]),active)],remainder='drop')),
        ('model',LogisticRegression(max_iter=3000,random_state=2027))])
    pipeline.fit(train[active],train.label)
    output={'predefined_threshold':threshold,'features_used':active,
            'features_omitted_all_missing':sorted(set(FEATURES)-set(active)),
            'technical_minima_not_clinical_validation':True,'partitions':{}}
    coef=pipeline.named_steps['model'].coef_[0]
    names=pipeline.named_steps['prepare'].get_feature_names_out()
    output['standardized_logit_coefficients']={str(k):float(v) for k,v in zip(names,coef)}
    for part,d in parts.items():
        # No individual probabilities are ever printed, saved or returned.
        p=pipeline.predict_proba(d[active])[:,1]; y=d.label.to_numpy(); a=p>=threshold
        tn,fp,fn,tp=confusion_matrix(y,a,labels=[0,1]).ravel()
        div=lambda n,m:float(n/m) if m else None
        tmp=pd.DataFrame({'episode_key':d.episode_key.to_numpy(),'y':y,'alert':a})
        ep_event=tmp[tmp.y==1].groupby('episode_key').alert.any()
        # Diagnostic calibration intercept/slope only; not used to recalibrate or refit.
        lp=np.log(np.clip(p,1e-7,1-1e-7)/np.clip(1-p,1e-7,1-1e-7))
        cal=LogisticRegression(C=1e6,max_iter=3000).fit(lp.reshape(-1,1),y)
        bins=np.array([0,.025,.05,.10,.20,.30,.50,.75,1.000000001]); codes=np.digitize(p,bins,right=False)-1
        reliability=[]
        for i in range(len(bins)-1):
            m=codes==i
            if m.sum(): reliability.append({'lower':float(bins[i]),'upper':min(1.,float(bins[i+1])),
                'n':int(m.sum()),'mean_predicted':float(p[m].mean()),'observed_fraction':float(y[m].mean())})
        output['partitions'][part]={'episodes':int(d.episode_key.nunique()),'patient_days':int(len(d)),
            'positive_patient_days':int(y.sum()),'positive_episodes':int(len(ep_event)),
            'confirmed_no_iaas_episodes':int(d.loc[d.outcome_confirmed.eq(0),'episode_key'].nunique()),
            'observed_prevalence':float(y.mean()),'roc_auc':float(roc_auc_score(y,p)),
            'pr_auc_average_precision':float(average_precision_score(y,p)),
            'brier_score':float(brier_score_loss(y,p)),
            'calibration_intercept_diagnostic':float(cal.intercept_[0]),
            'calibration_slope_diagnostic':float(cal.coef_[0,0]), 'reliability_bins':reliability,
            'sensitivity':div(tp,tp+fn),'specificity':div(tn,tn+fp),'ppv':div(tp,tp+fp),'npv':div(tn,tn+fn),
            'alerts_per_100_evaluated_patient_days':float(a.mean()*100),
            'event_episode_alert_coverage':float(ep_event.mean()),
            'missing_feature_fraction':{k:float(d[k].isna().mean()) for k in active}}
    return output


def synthetic_demo(seed=2027):
    """Entirely simulated episodes: no relationship to any actual hospital or patient."""
    rng=np.random.default_rng(seed); rows=[]
    plans=[('2022-01-01T00:00:00Z',700),('2023-01-01T00:00:00Z',420),('2024-01-01T00:00:00Z',420)]
    ep=0
    for start,n in plans:
        for _ in range(n):
            ep+=1; key=f'SYNTHETIC_{ep:08d}'; adm=pd.Timestamp(start)+pd.Timedelta(days=int(rng.integers(0,320)))
            age=int(rng.integers(30,86)); length=int(rng.integers(6,17)); exit_at=adm+pd.Timedelta(days=length)
            high=bool(rng.random()<.40); cvc=int(rng.random()<(0.75 if high else .20)); uc=int(rng.random()<(0.60 if high else .15)); mv=int(rng.random()<(0.45 if high else .05));
            prob=.12+.25*cvc+.15*uc+.10*mv; event=adm+pd.Timedelta(days=int(rng.integers(3,length-1)),hours=15) if rng.random()<prob else pd.NaT
            for day in range(length):
                idx=adm+pd.Timedelta(days=day,hours=8); prior=idx-pd.Timedelta(hours=2)
                pap=float(rng.choice([.5,.75,1.0])) if rng.random()<.4 else np.nan
                rows.append(dict(episode_key=key,admission_at=adm,index_at=idx,discharge_at=exit_at,followup_at=exit_at,
                    first_iaas_at=event,base_asof_at=adm,devices_asof_at=prior,pap_asof_at=prior if np.isfinite(pap) else pd.NaT,
                    outcome_confirmed=int(pd.notna(event)),age_years=age,cvc_present=cvc,urinary_catheter=uc,
                    mechanical_ventilation=mv,pap_adherence=pap))
    return pd.DataFrame(rows).assign(**{c:lambda df,c=c: df[c].map(lambda v:v.isoformat() if pd.notna(v) else None) for c in TIME_COLUMNS})


def self_test():
    cuts=['2023-01-01T00:00:00Z','2024-01-01T00:00:00Z','2025-01-01T00:00:00Z']; raw=synthetic_demo(); d,audit=build_cohort(raw,*cuts)
    assert audit['incomplete_72h_patient_days_censored']>0
    assert audit['post_event_or_prevalent_patient_days_excluded']>0
    assert d.groupby('episode_key').split.nunique().max()==1
    # Force a boundary through stays; windows crossing it must be purged.
    p,a=build_cohort(raw,'2022-05-15T00:00:00Z',cuts[1],cuts[2])
    assert a['temporal_purge_or_outside_patient_days']>0
    assert p.groupby('episode_key').split.nunique().max()==1
    assert d.loc[d.label.eq(1),'first_iaas_at'].gt(d.loc[d.label.eq(1),'index_at']).all()
    assert ((d.loc[d.label.eq(1),'first_iaas_at']-d.loc[d.label.eq(1),'index_at'])<=HORIZON).all()
    for name,bad in [('future',raw.assign(devices_asof_at=raw.index_at)),('case_only',raw[raw.outcome_confirmed.eq(1)]),
                      ('duplicate',pd.concat([raw,raw.iloc[:1]],ignore_index=True)),('identifier',raw.assign(nss='NOT_ALLOWED')),
                      ('single_snapshot',raw.groupby('episode_key',as_index=False).head(1))]:
        try: build_cohort(bad,*cuts)
        except ValueError: pass
        else: raise AssertionError(f'{name} should fail')
    try: fit_baseline(d[d.episode_key.isin(d.episode_key.unique()[:8])],.10)
    except ValueError: pass
    else: raise AssertionError('insufficient sample accepted')
    return d,audit


def main():
    parser=argparse.ArgumentParser(description=__doc__); src=parser.add_mutually_exclusive_group(required=True)
    src.add_argument('--synthetic-demo',action='store_true',help='Run simulated cohort and validation checks (no clinical data)')
    src.add_argument('--cohort',type=Path,help='Private pseudonymized research CSV conforming to exact contract')
    parser.add_argument('--research-authorized',action='store_true',help='Explicit confirmation of approved research only, NOT clinical use')
    parser.add_argument('--train-end'); parser.add_argument('--validation-end'); parser.add_argument('--test-end')
    parser.add_argument('--threshold',type=float,required=True,help='Threshold specified in protocol prior to any evaluation')
    parser.add_argument('--report',type=Path,help='Optional aggregate research report saved ONLY to a private location')
    args=parser.parse_args()
    try:
        if args.synthetic_demo:
            d,audit=self_test(); basis='SIMULACION 100% SINTETICA — NO ES RENDIMIENTO CLINICO'; checks='PASS'
        else:
            if not args.research_authorized or not all([args.train_end,args.validation_end,args.test_end]):
                abort('Cohorte real requiere autorización de investigación, corte temporal predefinido y protocolo aprobado.')
            d,audit=build_cohort(pd.read_csv(args.cohort,dtype=str),args.train_end,args.validation_end,args.test_end)
            basis='INVESTIGACION NO VALIDADA — NO USAR EN CLINICA'; checks='contract validated'
        result={'status':'RESEARCH_ONLY_NOT_DEPLOYABLE','data_basis':basis,'self_checks':checks,
                'cut_horizon_hours':72,'cohort_audit':audit,'metrics':fit_baseline(d,args.threshold)}
        if args.synthetic_demo:
            result['temporal_cuts_utc']=['2023-01-01T00:00:00Z','2024-01-01T00:00:00Z','2025-01-01T00:00:00Z']
        else: result['temporal_cuts_utc']=[args.train_end,args.validation_end,args.test_end]
        content=json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)
        if args.report:
            # Exclusive creation protects existing work; no individual predictions in output.
            with args.report.open('x',encoding='utf-8') as f: f.write(content+'\n')
        print(content)
    except ContractError as e:
        print(f'BLOQUEADO: {e}',file=sys.stderr)
        return 2
    except Exception:
        # Unexpected package/parse/filesystem errors are always generic; no clinical rows or file paths.
        print('BLOQUEADO: no pudo completarse la validación o el procesamiento local; revisar en entorno privado.',file=sys.stderr)
        return 2
    return 0

if __name__=='__main__': sys.exit(main())
