"""REDIAAS operativo: evidencia documentada por cama, no predicción clínica.
Usar exclusivamente tras la autorización de vigilancia activa. Las figuras y
las tablas de este módulo nunca incluyen identificadores nominales.
"""
from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
import re
import unicodedata
from collections import Counter
import pandas as pd
import plotly.graph_objects as go

ORDER = ['5B Norte','5B Sur','4B Norte','4B Sur','3B Norte','3B Sur','2B Norte','2B Sur','UCI','UTR','TMO','4A','3A','2A','1A']
ACTIVE = {'ingreso','hospitalizado en seguimiento','prealta'}
INACTIVE = {'defuncion','alta','sin paciente'}
STATUS_BED = {'ocupada':'Ocupada','vacia':'Vacía','bloqueada':'Bloqueada','contaminada':'Contaminada','descompuesta':'Descompuesta'}
ISO_TYPES = {'estandar':'Estándar','contacto':'Contacto','gotas':'Gotas','via aerea':'Vía aérea','protector':'Protector'}
RESULT_TYPES = {'preeliminar':'Preliminar','preliminar':'Preliminar','confirmado':'Confirmado'}
LAYER_IAAS = 'IAAS registradas'; LAYER_ISO = 'Precauciones'; LAYER_GERM = 'Microorganismos documentados'


def clean(value):
    if value is None or pd.isna(value): return ''
    return str(value).strip()


def norm(value):
    return ' '.join(''.join(c for c in unicodedata.normalize('NFKD',clean(value)) if not unicodedata.combining(c)).casefold().split())


def code(value): return clean(value).upper()

def yes(value): return norm(value) in {'si','true','1'}
def no(value): return norm(value) in {'no','false','0'}


def parse_dates(values):
    """ISO dates parse year-month-day; Mexican formatted dates parse day/month/year."""
    s=values.map(clean)
    is_iso=s.str.match(r'^\d{4}-\d{2}-\d{2}(?:$|[T ])')
    result=pd.Series(pd.NaT,index=s.index,dtype='datetime64[ns]')
    if is_iso.any():
        result.loc[is_iso]=pd.to_datetime(s[is_iso],format='mixed',errors='coerce',yearfirst=True,utc=True).dt.tz_localize(None)
    if (~is_iso).any():
        result.loc[~is_iso]=pd.to_datetime(s[~is_iso],format='mixed',errors='coerce',dayfirst=True,utc=True).dt.tz_localize(None)
    return result


def _date_scalar(value):
    if isinstance(value, pd.Timestamp):
        return value.tz_localize(None) if value.tzinfo is not None else value
    text=clean(value)
    if not text:return pd.NaT
    iso=bool(re.match(r"^\d{4}-\d{2}-\d{2}(?:$|[T ])",text))
    result=pd.to_datetime(text,errors='coerce',dayfirst=not iso,yearfirst=iso,utc=True)
    return result.tz_localize(None) if pd.notna(result) else pd.NaT


def read_worksheet_matrix(matrix, tab_name):
    """Repair only the documented Histórico header typo. No Sheet write.
    Any unrecognized duplicated/nonempty blank header fails closed; keep NSS as text.
    """
    if not matrix: return pd.DataFrame()
    headers=[clean(x) for x in matrix[0]]
    rows=[list(r) for r in matrix[1:]]
    while headers and not headers[-1]:
        ix=len(headers)-1
        if any(len(r)>ix and clean(r[ix]) for r in rows): raise ValueError('Columna con datos sin encabezado.')
        headers.pop()
    if not headers or not all(headers): raise ValueError('Encabezados vacíos no reconocidos.')
    if any(any(clean(x) for x in r[len(headers):]) for r in rows): raise ValueError('Datos fuera de los encabezados.')
    duplicates={k:v for k,v in Counter(headers).items() if v>1}
    corrected=False
    if duplicates:
        pair=['fec_inicio_iaas_2','fec_captura_2']
        if (norm(tab_name)=='historico' and duplicates=={pair[0]:2,pair[1]:2}
                and headers.count('iaas_validada_1')==headers.count('iaas_validada_2')==1
                and 'fec_inicio_iaas_1' not in headers and 'fec_captura_1' not in headers):
            i=headers.index('iaas_validada_1'); j=headers.index('iaas_validada_2')
            if i<j and headers[i+1:i+3]==pair and headers[j+1:j+3]==pair:
                headers[i+1:i+3]=['fec_inicio_iaas_1','fec_captura_1']; corrected=True
        if len(headers)!=len(set(headers)): raise ValueError('Encabezados duplicados no reconocidos.')
    df=pd.DataFrame([r[:len(headers)]+['']*max(0,len(headers)-len(r)) for r in rows],columns=headers)
    if 'piso_sector' in df and 'piso' not in df:
        df=df.rename(columns={'piso_sector':'piso'})
    elif 'piso_sector' in df and 'piso' in df:
        # Do not guess between two contradictory sector fields.
        mismatch=df.piso.map(norm).ne(df.piso_sector.map(norm)) & df.piso.map(clean).ne('') & df.piso_sector.map(clean).ne('')
        if mismatch.any(): raise ValueError('Columnas de sector discordantes.')
        df['piso']=df.piso.where(df.piso.map(clean).ne(''),df.piso_sector)
        df=df.drop(columns=['piso_sector'])
    df.attrs['historico_header_repaired']=corrected
    return df


@dataclass
class Snapshot:
    beds: pd.DataFrame  # safe map columns only; source positions and germ labels internal
    audit: dict


def _episode_key(row):
    """Local, transient comparison only; never return identifiers in Snapshot or figures."""
    key=clean(row.get('episode_key'))
    if key: return ('episode_key',key)
    nss=clean(row.get('nss')); ag=clean(row.get('ag_med')); adm=clean(row.get('fec_ingreso'))
    if not (nss and ag and adm): return None
    # A fully parsed admission date is required; don't infer from invalid strings.
    parsed=_date_scalar(row.get('fec_ingreso'))
    if pd.isna(parsed): return None
    # Leading zeros of NSS are preserved by matrix read; no fuzzy identity matching.
    return ('exact_episode',nss,ag,str(parsed))


def _row_status(row):
    p=norm(row.get('status_paciente')); c=norm(row.get('status_cama'))
    wants_active=p in ACTIVE or (p=='traslado' and c=='ocupada')
    if wants_active and c=='ocupada': return 'Ocupada conciliada',True
    if (p in ACTIVE and c!='ocupada') or (p in INACTIVE and c=='ocupada'):
        return 'Discordancia paciente/cama',False
    if p not in ACTIVE|INACTIVE|{'traslado'} or c not in STATUS_BED:
        return 'Estado incompleto o no reconocido',False
    if c=='ocupada': return 'Discordancia paciente/cama',False
    return STATUS_BED[c]+' registrada',False


def _evidence(row, active):
    result=dict(confirmed=0,signaled=0,iaas_answered=0,iaas_discordant=0,
                iso=(),iso_standard=False,iso_unknown=False,iso_discordant=False,
                germ_pre=(),germ_confirmed=(),cult_answered=0,cult_incomplete=0)
    if not active: return result
    for i in range(1,5):
        a=row.get(f'iaas_{i}'); v=row.get(f'iaas_validada_{i}')
        if yes(a) or no(a): result['iaas_answered']+=1
        if yes(a):
            result['confirmed' if yes(v) else 'signaled']+=1
        elif yes(v): result['iaas_discordant']+=1
    iso=clean(row.get('tp_aislamiento'))
    if iso:
        parts={norm(p) for p in re.split(r'[,;/+\n]+',iso) if clean(p)}
        values={ISO_TYPES[p] for p in parts if p in ISO_TYPES}
        result['iso_unknown']=bool(parts-set(ISO_TYPES))
        result['iso_standard']='Estándar' in values
        result['iso']=tuple(sorted(values-{'Estándar'}))
        result['iso_discordant']=bool(result['iso_standard'] and result['iso'])
    pre=[]; conf=[]
    for i in range(1,5):
        c=row.get(f'cultivo_{i}'); t=RESULT_TYPES.get(norm(row.get(f'tipo_resultado_{i}')))
        g=clean(row.get(f'germen_{i}'))
        if yes(c) or no(c): result['cult_answered']+=1
        if yes(c):
            if t and g:
                # Only a microorganism label (field germen) is used. No names/NSS in map or table.
                g=' '.join(g.split())[:100]
                (pre if t=='Preliminar' else conf).append(g)
            else: result['cult_incomplete']+=1
        elif g or t:
            result['cult_incomplete']+=1
    result['germ_pre']=tuple(pre);result['germ_confirmed']=tuple(conf)
    return result


def build_snapshot(source, coords):
    """Strict exact-bed reconciliation; ambiguous records never painted as active.
    Optional episode_key or NSS+ag_med+admission are used transiently only to detect
    duplicate active placements. No identifiers enter Snapshot, audit, plots or tables.
    """
    if not {'piso','cama','coord_x','coord_y'}.issubset(coords.columns): raise ValueError('Catálogo incompleto.')
    if not {'piso','cama','status_cama','status_paciente'}.issubset(source.columns): raise ValueError('Censo operativo incompleto.')
    c=coords[['piso','cama','coord_x','coord_y']].copy()
    c['cama']=c.cama.map(code);c['piso']=c.piso.map(clean)
    c[['coord_x','coord_y']]=c[['coord_x','coord_y']].apply(pd.to_numeric,errors='coerce')
    dup_catalog=set(c.loc[c.cama.duplicated(keep=False)&c.cama.ne(''),'cama'])
    bad_catalog_codes=set(c.loc[c.cama.eq('')|c.piso.eq('')|c[['coord_x','coord_y']].isna().any(axis=1),'cama'])
    c=c.loc[~c.cama.isin(dup_catalog|bad_catalog_codes)].copy()
    if c.empty: raise ValueError('No hay camas con ubicación verificable.')
    source=source.reset_index(drop=True).copy(); source['_bed']=source.cama.map(code)
    catalog_piso=c.set_index('cama').piso.to_dict()
    matched=source._bed.isin(catalog_piso)
    # Duplicate exact source rows with reliable episode key may be collapsed. If not
    # verifiable they are deliberately quarantined; two occupants can't share a bed.
    bybed={}; duplicate_beds=set(); collapse=0
    for bed, g in source.loc[matched].groupby('_bed',sort=False):
        if len(g)>1:
            row_dicts=[r.to_dict() for _,r in g.iterrows()]
            keys=[_episode_key(r) for r in row_dicts]
            equal=g.drop_duplicates().shape[0]==1
            if equal and keys[0] is not None and all(k==keys[0] for k in keys):
                collapse+=len(g)-1
            else:
                duplicate_beds.add(bed);continue
        bybed[bed]=int(g.index[0])
    # Duplicate active episode across distinct beds: exclude all its placements.
    episodes={}; no_episode_key=0
    for bed,pos in bybed.items():
        r=source.iloc[pos].to_dict(); st,active=_row_status(r)
        if active:
            key=_episode_key(r)
            if key is None: no_episode_key+=1
            else: episodes.setdefault(key,[]).append(bed)
    dup_episode_beds={bed for beds in episodes.values() if len(set(beds))>1 for bed in beds}
    rows=[]; piso_conflicts=0; missing_source_sector=0
    for bed,piso,x,y in c[['cama','piso','coord_x','coord_y']].itertuples(index=False,name=None):
        item={'cama':bed,'piso':piso,'coord_x':float(x),'coord_y':float(y),'source_pos':None,'active':False,'state':'Sin registro en censo'}
        ev=_evidence({},False)
        if bed in duplicate_beds: item['state']='Duplicado de cama; revisar'
        elif bed in dup_episode_beds: item['state']='Episodio en varias camas; revisar'
        elif bed in bybed:
            pos=bybed[bed]; r=source.iloc[pos].to_dict(); piso_src=norm(r.get('piso')); piso_cat=norm(piso)
            # The catalog defines exact sector; accept only exact sector or its coarse floor (2B/3B/4B/5B).
            compatible=(piso_src==piso_cat or (piso_src in {'2b','3b','4b','5b'} and piso_cat.startswith(piso_src+' ')))
            if piso_src and not compatible:
                item['state']='Sector discordante; revisar';piso_conflicts+=1
            else:
                if not piso_src: missing_source_sector+=1
                item['state'],item['active']=_row_status(r)
                item['source_pos']=pos if item['active'] else None
                ev=_evidence(r,item['active'])
        item.update(ev);rows.append(item)
    beds=pd.DataFrame(rows)
    audit={'catalog_beds':len(beds),'catalog_ambiguous_codes':len(dup_catalog),'catalog_invalid_codes':len(bad_catalog_codes),
           'catalog_overlapping_coordinates':int(beds.duplicated(['piso','coord_x','coord_y'],keep=False).sum()),
           'source_rows':len(source),'source_rows_without_exact_bed':int((~matched).sum()),
           'duplicate_beds_excluded':len(duplicate_beds),'duplicate_episode_beds_excluded':len(dup_episode_beds),
           'verified_exact_rows_collapsed':collapse,'source_sector_conflicts':piso_conflicts,
           'source_sector_missing':missing_source_sector,'active_rows_without_episode_key':no_episode_key,
           'status_conflicts':int(beds.state.eq('Discordancia paciente/cama').sum()),
           'status_incomplete':int(beds.state.eq('Estado incompleto o no reconocido').sum()),
           'iaas_slot_conflicts':int(beds.iaas_discordant.sum()),'precaution_conflicts':int(beds.iso_discordant.sum()),
           'unknown_precaution_rows':int(beds.iso_unknown.sum()),'culture_slots_incomplete':int(beds.cult_incomplete.sum())}
    return Snapshot(beds,audit)


def sector_beds(snapshot, sector):
    return snapshot.beds.copy() if norm(sector) in {'umae completa','todos','all',''} else snapshot.beds.loc[snapshot.beds.piso.map(norm).eq(norm(sector))].copy()


def summary(snapshot, sector):
    b=sector_beds(snapshot,sector); a=b[b.active]
    return {'catalog_beds':len(b),'occupied_verified':len(a),'confirmed_slots':int(a.confirmed.sum()),
            'occupied_with_confirmed':int(a.confirmed.gt(0).sum()),'signaled_slots':int(a.signaled.sum()),
            'occupied_extra_precautions':int(a.iso.map(bool).sum()),
            'occupied_documented_germs':int((a.germ_pre.map(bool)|a.germ_confirmed.map(bool)).sum()),
            'culture_pre_records':int(a.germ_pre.map(len).sum()),'culture_confirmed_records':int(a.germ_confirmed.map(len).sum()),
            'no_census_record':int(b.state.eq('Sin registro en censo').sum()),
            'excluded_discordance':int(b.state.str.contains('discordan|revisar|incompleto',case=False,regex=True).sum())}


def active_source_positions(snapshot,sector):
    b=sector_beds(snapshot,sector)
    return [int(x) for x in b.loc[b.active,'source_pos'].dropna()]


def _category(row, layer, filter_value, germ_filter):
    """Return only fixed labels, controlled precaution names, and integer counts."""
    if not row.active:
        if row.state=='Sin registro en censo': return 'Sin registro en censo','#80858d',16,0
        if any(x in norm(row.state) for x in ['discordan','revisar','incompleto']): return 'Discordancia o estado incompleto','#EAB308',24,0
        return 'Cama sin ocupación conciliada','#616D7B',15,0
    if layer==LAYER_IAAS:
        c,s=int(row.confirmed),int(row.signaled)
        if filter_value=='Confirmadas':
            if c: return 'IAAS validada (confirmada)','#EF4444',min(36,24+3*c),c
            if s: return 'IAAS señalada fuera del filtro','#8B9AAD',20,0
        elif filter_value=='Señaladas sin validar':
            if s: return 'IAAS señalada, no validada','#F97316',min(36,24+3*s),s
            if c: return 'IAAS confirmada fuera del filtro','#8B9AAD',20,0
        else:
            if c and s: return 'IAAS confirmada y señalada','#D946EF',min(36,24+3*(c+s)),c+s
            if c: return 'IAAS validada (confirmada)','#EF4444',min(36,24+3*c),c
            if s: return 'IAAS señalada, no validada','#F97316',min(36,24+3*s),s
        if row.iaas_discordant: return 'Validación discordante, revisar','#EAB308',24,0
        if row.iaas_answered: return 'Sin IAAS afirmada en campos registrados','#93A9BF',20,0
        return 'Ocupada, sin dato de IAAS','#80858d',18,0
    if layer==LAYER_ISO:
        if row.iso and (filter_value=='Todas' or filter_value in row.iso):
            return 'Precaución adicional registrada','#A78BFA',min(36,24+3*len(row.iso)),len(row.iso)
        if row.iso: return 'Precaución adicional fuera del filtro','#8B9AAD',20,0
        if row.iso_unknown: return 'Precaución no reconocida, revisar','#EAB308',24,0
        if row.iso_standard: return 'Estándar registrada','#60A5FA',20,0
        return 'Ocupada, sin dato de precaución','#80858d',18,0
    pre=[g for g in row.germ_pre if germ_filter=='Todos' or norm(g)==norm(germ_filter)]
    conf=[g for g in row.germ_confirmed if germ_filter=='Todos' or norm(g)==norm(germ_filter)]
    if filter_value=='Preliminares': conf=[]
    elif filter_value=='Confirmados':pre=[]
    a,b=len(pre),len(conf)
    if a and b:return 'Microorganismo preliminar y confirmado','#D946EF',min(36,24+3*(a+b)),a+b
    if b:return 'Microorganismo con resultado confirmado','#FB7185',min(36,24+3*b),b
    if a:return 'Microorganismo con resultado preliminar','#F59E0B',min(36,24+3*a),a
    if row.germ_pre or row.germ_confirmed:return 'Microorganismo documentado fuera del filtro','#8B9AAD',20,0
    if row.cult_incomplete:return 'Cultivo/resultado incompleto, revisar','#EAB308',24,0
    if row.cult_answered:return 'Sin microorganismo documentado','#93A9BF',20,0
    return 'Ocupada, sin dato de cultivo','#80858d',18,0


def layer_data(snapshot,sector,layer,filter_value,germ_filter='Todos'):
    b=sector_beds(snapshot,sector); rows=[]
    for r in b.itertuples():
        label,color,size,n=_category(r,layer,filter_value,germ_filter)
        rows.append({'cama':r.cama,'piso':r.piso,'coord_x':r.coord_x,'coord_y':r.coord_y,
                     'state':r.state,'label':label,'color':color,'size':size,'count':n,
                     'confirmed':int(r.confirmed),'signaled':int(r.signaled),
                     'precaution_count':len(r.iso),'precaution_types':', '.join(r.iso) if r.iso else ('Estándar' if r.iso_standard else ''),
                     'micro_pre_records':len(r.germ_pre),'micro_confirmed_records':len(r.germ_confirmed)})
    return pd.DataFrame(rows,columns=['cama','piso','coord_x','coord_y','state','label','color','size','count','confirmed','signaled','precaution_count','precaution_types','micro_pre_records','micro_confirmed_records'])


def build_figure(layer_df,sector,layer):
    fig=go.Figure()
    for label,q in layer_df.groupby('label',sort=False):
        # No raw source data is passed to Plotly. Controlled category, code, count only.
        if layer==LAYER_IAAS:
            data=q[['confirmed','signaled']].astype(int).values.tolist(); detail='Confirmadas: %{customdata[0]}<br>Señaladas: %{customdata[1]}'
        elif layer==LAYER_ISO:
            data=q[['precaution_count']].astype(int).values.tolist(); detail='Precauciones adicionales: %{customdata[0]}'
        else:
            data=q[['micro_pre_records','micro_confirmed_records']].astype(int).values.tolist(); detail='Resultado preliminar: %{customdata[0]}<br>Resultado confirmado: %{customdata[1]}'
        fig.add_trace(go.Scatter(x=q.coord_x.tolist(),y=q.coord_y.tolist(),text=q.cama.tolist(),mode='markers+text',textposition='top center',name=label,
            customdata=data,marker={'size':q['size'].tolist(),'color':q.color.tolist(),'line':{'width':1,'color':'#E5E7EB'}},
            hovertemplate='Cama %{text}<br>'+label+'<br>'+detail+'<extra></extra>'))
    fig.update_layout(title=f'{layer} — {sector}',height=600,yaxis_autorange='reversed',xaxis_title='Rejilla X',yaxis_title='Rejilla Y')
    return fig


def render_active_map(st,snapshot,sector,root='.',darken=lambda f:f):
    st.subheader('Mapa de vigilancia activa')
    st.caption('Evidencia del censo conciliada por código exacto de cama. Gris = dato no registrado/no disponible, nunca ausencia de riesgo. Los registros no prueban infección activa o causalidad.')
    a=snapshot.audit
    issue=(a['source_rows_without_exact_bed']+a['duplicate_beds_excluded']+a['duplicate_episode_beds_excluded']+a['source_sector_conflicts']+a['status_conflicts']+a['status_incomplete']+a['catalog_ambiguous_codes']+a['catalog_invalid_codes'])
    if issue:
        st.warning(f"Cotejo UMAE: {a['source_rows_without_exact_bed']} renglones sin cama exacta; {a['duplicate_beds_excluded']} camas duplicadas; {a['duplicate_episode_beds_excluded']} camas con episodio en varias ubicaciones; {a['source_sector_conflicts']} diferencias de sector; {a['status_conflicts']+a['status_incomplete']} estados inconsistentes o incompletos. No se pintan como ocupadas conciliadas.")
    if a['active_rows_without_episode_key']:
        st.caption(f"{a['active_rows_without_episode_key']} camas ocupadas con clave de episodio no verificable; no se garantiza el conteo de personas únicas. Se muestran camas, no pacientes únicos.")
    if a['iaas_slot_conflicts']+a['precaution_conflicts']+a['unknown_precaution_rows']+a['culture_slots_incomplete']:
        st.caption(f"Alertas de calidad UMAE: {a['iaas_slot_conflicts']} validaciones IAAS discordantes; {a['precaution_conflicts']+a['unknown_precaution_rows']} precauciones discordantes/no reconocidas; {a['culture_slots_incomplete']} registros de cultivo incompletos o discordantes.")
    layer=st.selectbox('Capa operativa',[LAYER_IAAS,LAYER_ISO,LAYER_GERM],key='active_map_layer')
    b=sector_beds(snapshot,sector)
    germ_filter='Todos'
    if layer==LAYER_IAAS: filters=['Todas','Confirmadas','Señaladas sin validar']
    elif layer==LAYER_ISO: filters=['Todas','Contacto','Gotas','Vía aérea','Protector']
    else:
        filters=['Todos','Preliminares','Confirmados']
        values=sorted({g for r in b.itertuples() for g in (*r.germ_pre,*r.germ_confirmed)},key=norm)
        if values:
            germ_filter=st.selectbox('Microorganismo documentado (campo germen)',['Todos']+values,key='active_map_germ')
        st.caption('Un resultado microbiológico documentado no equivale a IAAS; no se interpreta colonización/infección sin valoración.')
    filter_value=st.selectbox('Filtrar capa',filters,key='active_map_filter_'+('iaas' if layer==LAYER_IAAS else 'iso' if layer==LAYER_ISO else 'germ'))
    v=layer_data(snapshot,sector,layer,filter_value,germ_filter)
    if norm(sector) in {'umae completa','todos','all',''}:
        st.info('Selecciona un sector para ver los puntos y el plano de referencia. Los sectores no se superponen en un solo mapa.')
        if not v.empty:
            totals=v.groupby('piso',as_index=False)['count'].sum().rename(columns={'piso':'Sector','count':'Registros de la capa filtrada'})
            st.dataframe(totals,hide_index=True,use_container_width=True)
        return
    if v.empty:
        st.info('No hay camas del catálogo para este sector; no se inventan ubicaciones.');return
    if norm(sector)=='uci':
        st.info('UCI remodelada: el plano actual debe ratificarse. Se muestra tabla por cama, sin mapa espacial.')
    else:
        if sector in ORDER:
            plano=Path(root)/'data'/'planos'/f'{sector}.png'
            if plano.is_file():
                with st.expander('Ver plano de referencia (sin superponer puntos)'):
                    st.image(str(plano),use_container_width=True,caption='Plano local de referencia; la rejilla no ha sido calibrada a píxeles.')
        if v.duplicated(['coord_x','coord_y'],keep=False).any():
            st.caption('El catálogo tiene coordenadas coincidentes; revisa la tabla completa para las camas superpuestas. No se desplazan puntos inventando coordenadas.')
        st.plotly_chart(darken(build_figure(v,sector,layer)),use_container_width=True)
    col={'cama':'Cama','state':'Estado de cama','label':'Capa / resultado','count':'Registros de capa','confirmed':'IAAS confirmadas','signaled':'IAAS señaladas',
         'precaution_types':'Precauciones documentadas','micro_pre_records':'Microorganismos preliminares','micro_confirmed_records':'Microorganismos confirmados'}
    st.dataframe(v[list(col)].rename(columns=col),hide_index=True,use_container_width=True)


def deduplicated_event_curve(data, sector='UMAE completa', by='onset'):
    """Conservative event-key grouping across daily snapshots (nominal key stays local).
    No event ID exists in the available contract. Exclude uncertain keys/attribution.
    Return only daily aggregates and audit counts, never IDs or source rows.
    """
    if by not in {'onset','capture'}:raise ValueError('Curva no reconocida')
    slots=[]; incomplete=0
    for i in range(1,5):
        fields=[f'iaas_{i}',f'iaas_validada_{i}',f'tp_iaas_{i}',f'fec_inicio_iaas_{i}',f'fec_captura_{i}']
        if fields[0] not in data:continue
        confirmed=data[fields[0]].map(yes)
        if fields[1] in data:confirmed&=data[fields[1]].map(yes)
        else:continue
        for _,r in data.loc[confirmed].iterrows():
            record=r.to_dict(); ep=_episode_key(record); typ=norm(record.get(fields[2])); onset=_date_scalar(record.get(fields[3]))
            cap=_date_scalar(record.get(fields[4])); piso=norm(record.get('piso'))
            if not ep or not typ or pd.isna(onset):incomplete+=1;continue
            slots.append({'key':(ep,typ,onset.normalize()),'onset':onset.normalize(),'capture':cap.normalize() if pd.notna(cap) else pd.NaT,'sector':piso})
    audit={'incomplete_confirmed_slots':incomplete,'deduplicated_snapshot_slots':0,'ambiguous_sector_events':0,'ambiguous_capture_dates':0,'capture_date_missing':0}
    counts=[]
    if slots:
        x=pd.DataFrame(slots);audit['deduplicated_snapshot_slots']=len(x)-x.key.nunique()
        for _,g in x.groupby('key',sort=False):
            sectors=set(g.sector)-{''}
            if norm(sector) not in {'umae completa','todos','all',''}:
                if len(sectors)!=1 or g.sector.eq('').any():
                    audit['ambiguous_sector_events']+=1;continue
                if norm(sector) not in sectors:continue
            dates=g[by].dropna().unique()
            if len(dates)>1: audit['ambiguous_capture_dates']+=1;continue
            if not len(dates):audit['capture_date_missing']+=1;continue
            counts.append(pd.Timestamp(dates[0]))
    series=pd.Series(counts,dtype='datetime64[ns]').value_counts().sort_index().rename_axis('fecha_dia').reset_index(name='registros')
    return series,audit
