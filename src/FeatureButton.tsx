import { ButtonItem, PanelSectionRow } from "@decky/ui";

export type Section = "files" | "pilot" | "studio" | "history" | "wetype";
export type Menu = {active?: Section; toggle: (section:Section)=>void};

export default function FeatureButton({menu,id,label,status}:{
  menu:Menu; id:Section; label:string; status?:string
}) {
  const open = menu.active === id;
  return <PanelSectionRow>
    <ButtonItem layout="below" onClick={()=>menu.toggle(id)}>
      <span style={{display:"flex",alignItems:"center",gap:8,width:"100%"}}>
        <span style={{flex:1,textAlign:"left"}}>{label}</span>
        {status && <span style={{fontSize:12,opacity:.85}}>{status}</span>}
        <span aria-hidden="true">{open ? "▴" : "▾"}</span>
      </span>
    </ButtonItem>
  </PanelSectionRow>;
}
