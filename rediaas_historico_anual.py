"""REDIAAS: historical counts of confirmed IAAS, never individual risk."""
from pathlib import Path
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go

ORDER = ["5B Norte","5B Sur","4B Norte","4B Sur","3B Norte","3B Sur",
         "2B Norte","2B Sur","UCI","UTR","TMO","4A","3A","2A","1A"]

def read_history(root):
    root = Path(root)
    specs = {
        "control": ("REDIAAS_control_anual.csv", ["anio","registros_iaas","registros_con_cama"]),
        "service": ("REDIAAS_historico_servicio.csv", ["anio","servicio","registros_iaas"]),
        "typ": ("REDIAAS_historico_tipo.csv", ["anio","servicio","tipo","registros_iaas"]),
        "bed": ("REDIAAS_historico_cama.csv", ["anio","cama","piso","registros_iaas"]),
    }
    frames = {}
    for k, (filename, columns) in specs.items():
        d = pd.read_csv(root / filename, dtype=str, keep_default_na=False)
        if list(d.columns) != columns:
            raise ValueError("Unexpected history schema")
        for c in ["anio","registros_iaas","registros_con_cama"]:
            if c in d:
                v = pd.to_numeric(d[c], errors="raise")
                if v.isna().any() or (v < 0).any() or (v % 1 != 0).any():
                    raise ValueError("Invalid counts")
                d[c] = v.astype(int)
        keys = [c for c in columns if c not in {"registros_iaas","registros_con_cama"}]
        if d.duplicated(keys).any():
            raise ValueError("Repeated keys")
        frames[k] = d
    control = frames["control"].set_index("anio")
    years = control.index
    total = control.registros_iaas
    mapped = control.registros_con_cama
    if not years.size or (mapped > total).any():
        raise ValueError("Invalid coverage")
    for key, expected in [("service",total),("typ",total),("bed",mapped)]:
        grouped = frames[key].groupby("anio").registros_iaas.sum()
        if not grouped.index.isin(years).all() or not grouped.reindex(years, fill_value=0).equals(expected):
            raise ValueError("Totals do not reconcile")
    return frames

def render_historico(st, darken=lambda fig:fig, root="."):
    st.subheader("Histórico de IAAS confirmadas")
    st.caption("Cortes anuales 26 de diciembre previo a 25 de diciembre del año indicado.")
    try:
        d=read_history(root)
        coords=pd.read_csv(Path(root)/"plantilla_coordenadas_camas.csv",dtype={"cama":str})
        coords["cama"]=coords.cama.str.strip().str.upper()
        coords["piso"]=coords.piso.str.strip()
        coords[["coord_x","coord_y"]]=coords[["coord_x","coord_y"]].apply(pd.to_numeric,errors="coerce")
        coords=coords.dropna(subset=["cama","piso","coord_x","coord_y"])
        coords=coords[~coords.cama.duplicated(keep=False)]
    except (OSError,ValueError,KeyError):
        st.error("No se pudo validar el histórico. No se muestran cifras parciales.")
        return
    c=d["control"].sort_values("anio")
    years=c.anio.tolist()
    year=st.selectbox("Año del histórico",years,index=len(years)-1,key="hist_anio")
    row=c[c.anio.eq(year)].iloc[0]
    a,b,cc=st.columns(3)
    a.metric("IAAS confirmadas",int(row.registros_iaas))
    b.metric("Con localización compatible",int(row.registros_con_cama))
    cc.metric("Sin ubicación verificable",int(row.registros_iaas-row.registros_con_cama))
    st.warning("Frecuencias de registros, no probabilidad individual. No existe denominador de población en riesgo por cama. El gris significa sin registro asignado, no ausencia de infección.")
    t1,t2,t3=st.tabs(["Tendencia anual","Servicio y tipo","Mapa por sector"])
    with t1:
        fig=px.bar(c,x="anio",y="registros_iaas",text="registros_iaas",
                   labels={"anio":"Año","registros_iaas":"IAAS confirmadas"})
        fig.update_xaxes(type="category")
        st.plotly_chart(darken(fig),use_container_width=True)
    with t2:
        sv=d["service"]; sv=sv[sv.anio.eq(year)].sort_values("registros_iaas")
        fig=px.bar(sv,y="servicio",x="registros_iaas",orientation="h",height=max(450,len(sv)*28),
                   labels={"servicio":"Servicio","registros_iaas":"Registros"})
        st.plotly_chart(darken(fig),use_container_width=True)
        opt=["Todos"]+sorted(sv.servicio.unique().tolist())
        servicio=st.selectbox("Servicio para el detalle",opt,key="hist_servicio")
        typ=d["typ"]; typ=typ[typ.anio.eq(year)]
        if servicio!="Todos":
            typ=typ[typ.servicio.eq(servicio)]
        counts=typ.groupby("tipo",as_index=False).registros_iaas.sum().sort_values("registros_iaas",ascending=False)
        st.dataframe(counts.rename(columns={"tipo":"Tipo de IAAS","registros_iaas":"Registros"}),hide_index=True,use_container_width=True)
    with t3:
        st.caption("La asignación se verifica únicamente con código exacto y fechas compatibles. El sector histórico es el del catálogo vigente; no prueba adquisición en esa cama.")
        # La fuente histórica puede indicar solo 2B/3B/4B; el catálogo vigente
        # distingue Norte/Sur. El código de cama es único, y su sector se toma
        # únicamente del catálogo vigente (no se inventa ubicación histórica).
        bed=d["bed"]; bed=bed[bed.anio.eq(year)].copy()
        bed["cama"]=bed.cama.str.strip().str.upper()
        bed=bed.rename(columns={"piso":"piso_original"}).merge(
            coords[["cama","piso"]], on="cama", how="left", validate="many_to_one"
        )
        unmapped=int(bed.loc[bed.piso.isna(),"registros_iaas"].sum())
        if unmapped:
            st.warning(f"{unmapped} registros asociados a cama no se ubican en el catálogo vigente; no se pintan en el mapa.")
        available=set(coords.piso.unique())
        floors=[x for x in ORDER if x in available]+sorted(available-set(ORDER))
        if not floors:
            st.info("No hay sectores en catálogo.")
            return
        floor=st.selectbox("Sector",floors,key="hist_sector")
        if floor.strip().upper()=="UCI":
            st.info("UCI remodelada: falta plano ratificado. Se muestran únicamente registros con localización verificada.")
            st.dataframe(bed[bed.piso.eq(floor)][["cama","registros_iaas"]],hide_index=True,use_container_width=True)
            return
        # El plano del sector se muestra como referencia local y separada. Las
        # coordenadas de catálogo son de rejilla; no se han calibrado a píxeles.
        plano=Path(root)/"data"/"planos"/f"{floor}.png"
        if floor in ORDER and plano.is_file():
            with st.expander("Ver plano del sector (referencia visual)"):
                st.image(str(plano), use_container_width=True,
                         caption="El plano es una referencia visual; los puntos del gráfico de camas no están superpuestos ni calibrados a la imagen.")
        bed_sector=(bed[bed.piso.eq(floor)].groupby("cama",as_index=False)
                    .registros_iaas.sum())
        st.caption(f"Registros asignados a camas de este sector: {int(bed_sector.registros_iaas.sum())}.")
        p=coords[coords.piso.eq(floor)].merge(bed_sector,on="cama",how="left",validate="1:1")
        fig=go.Figure()
        n=p[p.registros_iaas.isna()]
        if not n.empty:
            fig.add_trace(go.Scatter(x=n.coord_x,y=n.coord_y,text=n.cama,mode="markers+text",textposition="top center",
                name="Sin registro asignado",marker={"size":22,"color":"#8a9099"},hovertemplate="Cama %{text}<br>Sin registro asignado<extra></extra>"))
        y=p[p.registros_iaas.notna()]
        if not y.empty:
            fig.add_trace(go.Scatter(x=y.coord_x,y=y.coord_y,text=y.cama,customdata=y.registros_iaas.astype(int).tolist(),
                mode="markers+text",textposition="top center",name="Localización verificada",
                marker={"size":26,"color":y.registros_iaas,"colorscale":"YlOrRd","cmin":0,
                        "cmax":max(1,int(bed.registros_iaas.max())),"showscale":True,"colorbar":{"title":"Registros"}},
                hovertemplate="Cama %{text}<br>IAAS: %{customdata}<extra></extra>"))
        fig.update_layout(title=f"Frecuencia histórica — {floor}",height=650,yaxis_autorange="reversed")
        st.plotly_chart(darken(fig),use_container_width=True)


