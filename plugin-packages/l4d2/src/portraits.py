"""Survivor-specific VGUI filenames shared by the renderer and VPK builder."""

SIZES = {"hud":(128,128), "lobby":(256,256), "incap":(256,128)}


def names(role,slot):
    lobby = ('select_'+role.lower() if role in ('Bill','Louis','Zoey','Francis')
             else 's_panel_lobby_'+slot)
    return dict(hud='s_panel_'+slot,lobby=lobby,incap='s_panel_'+slot+'_incap')


def framing(data):
    import numpy as np
    xyz = data["xyz"]
    height = np.ptp(xyz[:,2])
    eyes = xyz[data['eye_vertices']]
    if len(eyes) and np.ptp(eyes[:,0]) > .018*height:
        centre = (eyes.max(0)+eyes.min(0))*.5
        span = np.clip(np.ptp(eyes[:,0]),.053*height,.091*height)
    else:
        centre = np.array([0,-.05*height,xyz[:,2].max()-.11*height])
        span = height*.065
    return centre,span


def incap_panel(icon):
    """Compose the downed panel in top-left HUD coordinates, then flip for Blender."""
    import numpy as np
    width,height=SIZES['incap']
    panel=np.zeros((height,width,4),np.float32)
    y,x=np.mgrid[:height,:width]
    # The game draws the scratched bar at y=64..79 and the name below it.
    # Leave the outside transparent and put only neutral backing under both.
    panel[61:111,20:218]=(.025,.027,.032,.82)
    panel[63:81,22:216]=(.012,.012,.016,1)
    panel[81:83,20:218]=(.23,.24,.24,.9)
    band=(x>=75)&(y>=20)&(y<61)&(x<218)&(x+y<264)
    panel[band]=(.055,.063,.075,.78)
    panel[59:61,75:218]=(.28,.29,.29,.9)
    # Keep the actual portrait clear of the bar and of the left viewport clip.
    panel[2:62,19:79]=(.05,.04,.04,1)
    panel[3:61,20:78]=(.92,.10,.10,1)
    panel[6:58,23:75]=icon[::-1]
    # White first-aid mark and a small pulse line, legible without localised text.
    panel[29:51,94:102]=(.95,.95,.92,1)
    panel[36:44,87:109]=(.95,.95,.92,1)
    line=[(118,41),(135,41),(140,35),(145,48),(152,26),(159,53),
          (165,41),(178,41),(183,36),(188,41),(205,41)]
    for (ax,ay),(bx,by) in zip(line,line[1:]):
        dx,dy=bx-ax,by-ay
        t=np.clip(((x-ax)*dx+(y-ay)*dy)/(dx*dx+dy*dy),0,1)
        dist=np.hypot(x-ax-t*dx,y-ay-t*dy)
        a=np.clip(1.75-dist,0,1)[...,None]
        panel+=a*(np.array([.89,.89,.85,1])-panel)
    return np.ascontiguousarray(panel[::-1])
