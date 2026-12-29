const root = document.querySelector('#app');
const browserOnly = document.querySelector('meta[name=playlist-studio-mode]')?.content === 'browser';
const browserAPI = browserOnly ? import('./browser-demo.js') : null;
const icons = {
  home:'<path d="m3 10 9-7 9 7v10a1 1 0 0 1-1 1h-5v-7H9v7H4a1 1 0 0 1-1-1z"/>',
  plus:'<path d="M12 5v14M5 12h14"/>', spark:'<path d="M12 2v5m0 10v5M2 12h5m10 0h5M5 5l3 3m8 8 3 3M5 19l3-3m8-8 3-3"/>',
  refresh:'<path d="M20 7v5h-5M4 17v-5h5"/><path d="M5.5 7a7.5 7.5 0 0 1 12-2L20 9m-16 6 2.5 4A7.5 7.5 0 0 0 18.5 17"/>',
  list:'<path d="M4 5h16M4 10h16M4 15h10M4 20h7"/><path d="m17 15 3 2-3 2z"/>',
  music:'<path d="M9 18V5l11-2v13M9 9l11-2"/><ellipse cx="6" cy="18" rx="3" ry="2"/><ellipse cx="17" cy="16" rx="3" ry="2"/>',
  mic:'<rect x="9" y="2" width="6" height="12" rx="3"/><path d="M5 10v2a7 7 0 0 0 14 0v-2m-7 9v3m-3 0h6"/>',
  arrow:'<path d="M5 12h14m-6-6 6 6-6 6"/>', back:'<path d="m11 6-6 6 6 6m-6-6h15"/>',
  external:'<path d="M13 5h6v6m0-6-9 9m8-1v6H5V6h6"/>',
  trash:'<path d="M4 7h16M9 7V4h6v3m3 0-1 13H7L6 7m4 4v6m4-6v6"/>',
  link:'<path d="m10 13 4-4m-7 7-1 1a3 3 0 0 1-4-4l4-4a3 3 0 0 1 4 0m4 6a3 3 0 0 0 4 0l4-4a3 3 0 0 0-4-4l-1 1"/>',
};
const icon = name => '<svg class="icon" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">'+(icons[name]||'')+'</svg>';
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const safeLink = value => { try { const url = new URL(value); return url.protocol === 'https:' && url.hostname === 'open.spotify.com' ? url.href : ''; } catch { return ''; } };
const links = [
  ['home','Home','home'], ['generate','Generate a Playlist','spark'], ['update','Update Playlists','refresh'],
  ['playlists','View existing playlists','list'], ['delete','Delete Playlists','trash'], ['songs','Browse song catalog','music'], ['podcasts','Browse podcast catalog','mic'],
];
const sources = [['playlist','Specific playlists'],['genre','Genres'],['similar_song','Songs similar to specific songs'],['similar_artist','Songs by or similar to specific artists'],['artist','Songs by specific artists']];
let state = {tracks:[],podcasts:[],playlists:[]}, schedule = {}, timezones = [], page = 'home', modal = '', filter = '', error = '', notice = '', job = null, draft = null, step = '', deleteId = '', deletionBusy = false;
const csv = text => [...String(text || '').matchAll(/(?:^|,)\s*(?:"((?:[^"]|"")*)"|([^,]*))/g)]
  .map(match => (match[1]?.replaceAll('""','"') ?? match[2]).trim()).filter(Boolean);
const action = (label, kind, attr='', glyph='') => '<button class="'+kind+'" '+attr+'>'+esc(label)+(glyph ? icon(glyph) : '')+'</button>';
const tile = ({label, desc='', glyph, attr, color='', selected=false}) => '<button class="tile '+color+(selected?' selected':'')+'" '+attr+'><span class="symbol">'+icon(glyph)+'</span><span><strong>'+esc(label)+'</strong>'+(desc?'<small>'+esc(desc)+'</small>':'')+'</span>'+icon('arrow')+'</button>';
const meter = value => '<div class="progress" role="progressbar" aria-valuenow="'+value+'" aria-valuemin="0" aria-valuemax="100" aria-label="Progress"><div style="width:'+value+'%"></div></div>';
const messages = () => (notice?'<p class="notice" role="status">'+esc(notice)+'</p>':'')+(error?'<p class="error" role="alert">'+esc(error)+'</p>':'');
const titles = {home:'Studio overview',generate:'Generate a Playlist',update:'Update Playlists',playlists:'Existing playlists',delete:'Delete Playlists',songs:'Song catalog',podcasts:'Podcast catalog',run:'Playlist run'};
const menu = () => action('Back to menu','secondary','data-nav="home"','back');
const logo = '<img src="./icon.svg" alt="">Playlist Studio';
function shell(body) {
  const nav = links.map(([id,label,glyph], i) => (i===1?'<span class="nav-label">Create & refresh</span>':i===3?'<span class="nav-label">Your library</span>':'')+
    '<button data-nav="'+id+'"'+(page===id?' class="active" aria-current="page"':'')+'>'+icon(glyph)+esc(label)+'</button>').join('');
  const account = state.live?'Spotify connected':'Demo mode';
  return '<div class="shell"><aside class="sidebar"><a class="brand" href="./" data-nav="home">'+logo+'</a><nav class="nav" aria-label="Main menu">'+nav+'</nav><button class="account" data-act="connect"><span><i></i>'+account+'</span>'+icon('link')+'</button></aside><div class="workspace"><header class="topbar"><strong>'+titles[page]+'</strong><a class="mobile-brand" href="./" data-nav="home">'+logo+'</a><button data-act="connect"><i></i>'+account+'</button></header><main class="content">'+body+'</main></div></div>';
}
function home() {
  return '<section class="hero"><div class="hero-content"><h1>Playlist<br>Studio</h1><p>Build and refresh playlists from your song and podcast catalogs.</p>'+
    action('Generate a Playlist','primary','data-nav="generate"','arrow')+'</div><div class="vinyl" aria-hidden="true"></div><div class="orbit" aria-hidden="true"></div></section>'+
    '<h2 class="section-title">Playlist tools</h2><div class="action-grid">'+tile({label:'Generate a Playlist',desc:'Build a playlist one step at a time',glyph:'spark',attr:'data-nav="generate"'})+
    tile({label:'Update Playlists',desc:'Refresh songs and podcast episodes',glyph:'refresh',attr:'data-nav="update"'})+tile({label:'Delete Playlists',desc:'Remove a Studio playlist',glyph:'trash',attr:'data-nav="delete"'})+'</div>'+
    '<h2 class="section-title">Your library</h2><div class="library-grid">'+[
      ['playlists','View existing playlists',state.playlists.length+' saved', 'list','blue'],
      ['songs','Browse song catalog',state.tracks.length+' / 500 songs','music','purple'],
      ['podcasts','Browse podcast catalog',state.podcasts.length+' / 50 shows','mic','gold'],
    ].map(([id,label,desc,glyph,color])=>tile({label,desc,glyph,color,attr:'data-nav="'+id+'"'})).join('')+'</div>';
}
function catalogRows() {
  const songs = page === 'songs';
  const rows = (songs ? state.tracks : state.podcasts).map(row => {
    const credit = songs ? (row.artists||[]).map(a=>a.name).join(', ') : (row.publishers||[]).join(', ');
    const tags = songs ? [...new Set((row.categories||[]).map(category=>category.name))] : [];
    return {row,credit,tags};
  }).filter(({row,credit,tags})=>[row.name,credit,...tags].join(' ').toLowerCase().includes(filter.toLowerCase()));
  if (!rows.length) return '<p class="empty">'+(filter?'No catalog matches.':'Your catalog is empty.')+'</p>';
  return rows.map(({row,credit,tags}) => {
    const link = safeLink(row.spotify_url);
    return '<div class="row"><span class="mini-art">'+icon(songs?'music':'mic')+'</span><div class="row-info"><strong>'+esc(row.name)+'</strong><small>'+esc(credit || (songs?'Saved track':'Saved show'))+(songs&&row.bpm?' · '+esc(Math.round(row.bpm))+' BPM':'')+'</small></div><div class="tags">'+tags.slice(0,3).map(tag=>'<span class="tag">'+esc(tag)+'</span>').join('')+'</div>'+(link?'<a href="'+esc(link)+'" aria-label="Open '+esc(row.name)+' in Spotify" target="_blank" rel="noopener">'+icon('external')+'</a>':'')+'</div>';
  }).join('');
}
function catalog() {
  const songs = page === 'songs', count = songs?state.tracks.length:state.podcasts.length;
  return '<div class="heading"><div><h1>'+titles[page]+'</h1><p>'+count+(songs?' of 500 songs':' of 50 shows')+'</p></div>'+
    action(songs?'Add song':'Add podcast','primary','data-act="add"','plus')+'</div>'+
    '<input class="input search" id="catalog-search" type="search" placeholder="Search '+(songs?'songs, artists or tags':'podcasts or publishers')+'" aria-label="Search catalog" value="'+esc(filter)+'">'+
    '<div class="rows" id="catalog-rows">'+catalogRows()+'</div><div class="footer-actions">'+menu()+'</div>';
}
function playlists() {
  const list = state.playlists.map(playlist => {
    const link=safeLink(playlist.spotify_url);
    return '<details class="row playlist-row"><summary><span class="mini-art">'+icon('list')+'</span><div class="row-info"><strong>'+esc(playlist.name)+'</strong><small>'+playlist.items.length+' items'+(playlist.test_fixture?' · Test playlist':playlist.demo?' · Demo':playlist.status!=='complete'?' · Needs review':'')+'</small></div>'+icon('arrow')+'</summary>'+
      '<ol class="stack">'+playlist.items.map(item=>'<li>'+esc(item.name)+' <span class="subtle">· '+esc(item.type)+'</span></li>').join('')+'</ol>'+
      (link?'<a class="summary-link" href="'+esc(link)+'" target="_blank" rel="noopener">Open in Spotify '+icon('external')+'</a>':'')+'</details>';
  }).join('');
  return '<div class="heading"><div><h1>Existing playlists</h1><p>Playlists saved in this project.</p></div>'+action('Generate','primary','data-nav="generate"','plus')+'</div><div class="rows">'+(list||'<p class="empty">No playlists have been saved yet.</p>')+'</div><div class="footer-actions">'+menu()+'</div>';
}
function canDelete(p) {
  return typeof p.name==='string' && Boolean(p.name.trim()) && !p.test_fixture && Boolean(p.demo)===!state.live &&
    ['complete','in_progress'].includes(p.status) && /^[A-Za-z0-9]{22}$/.test(p.spotify_playlist_id||'') &&
    (p.spotify_uri==null || p.spotify_uri==='spotify:playlist:'+p.spotify_playlist_id) &&
    (p.created_by==='playlist-studio' || (!('created_by' in p) &&
      (['songs_only','generic','custom'].includes(p.layout) || ['songs_only','songs_and_podcasts'].includes(p.mode))));
}
function deletePage() {
  const rows=state.playlists.filter(canDelete);
  return '<div class="heading"><div><h1>Delete Playlists</h1><p>Remove playlists created in Playlist Studio.</p></div></div>'+
    '<p class="notice">'+(state.live?'This removes the playlist from your Spotify library and Studio memory. Other listeners may still have access.':'Demo playlists are removed from this browser or local demo storage.')+'</p>'+
    '<div class="rows">'+(rows.length?rows.map(p=>'<div class="row"><span class="mini-art">'+icon('list')+'</span><div class="row-info"><strong>'+esc(p.name)+'</strong><small>'+esc(p.pending_deletion?'Deletion pending':p.items?.length+' items')+'</small></div>'+
      action(p.pending_deletion?'Resume':'Delete','secondary','data-act="confirm-delete" data-id="'+esc(p.spotify_playlist_id)+'"','trash')+'</div>').join(''):'<p class="empty">No eligible Studio playlists are saved.</p>')+'</div><div class="footer-actions">'+menu()+'</div>';
}
const startDraft = () => ({mode:'',count:6,layout:'',gap:2,choices:[],song:{sources:[{source_type:'catalog',inputs:''}]},shows:[],custom:{},name:'',descriptionMode:'empty',description:''});
function slots() {
  if (draft.mode==='songs_only') return Array.from({length:draft.count},()=>({type:'song',key:'song'}));
  if (draft.layout==='generic') return Array.from({length:draft.count},(_,i)=>i%(draft.gap+1)===0?{type:'podcast',key:'shows'}:{type:'song',key:'song'});
  const list=[];
  draft.choices.forEach((kind,index)=>{
    if (kind==='fill_rest_with_songs') while(list.length<draft.count) list.push({type:'song',key:'slot'+index});
    else if (kind?.type==='fill_songs') for(let i=0;i<kind.count;i++) list.push({type:'song',key:'slot'+index});
    else list.push({type:kind,key:'slot'+index});
  });
  return list;
}
function sequence() {
  const flow=['mode','count'];
  if (draft.mode==='songs_only') flow.push('song');
  if (draft.mode==='mix') {
    flow.push('layout');
    if (draft.layout==='generic') flow.push('gap','shows',...(slots().some(s=>s.type==='song')?['song']:[]));
    if (draft.layout==='custom') {
      flow.push('slots');
      if(slots().length===draft.count) flow.push(...new Set(slots().map(s=>s.key)));
    }
  }
  if(step==='fill_songs' && flow.includes('slots')) flow.splice(flow.indexOf('slots')+1,0,'fill_songs');
  return [...flow,'name','description','review'];
}
function field(label, name, value='', type='text', extra='') {
  return '<label class="field">'+esc(label)+'<input class="input" name="'+esc(name)+'" type="'+type+'" value="'+esc(value)+'" '+extra+'></label>';
}
function option(label, glyph, value, key, selected=false, desc='') {
  return tile({label,glyph,desc,attr:'data-select="'+key+'" data-value="'+value+'"',selected});
}
function showChoices(ids) {
  if (!state.podcasts.length) return '<p class="notice">Add a show to the podcast catalog first.</p>';
  return '<div class="check-list">'+state.podcasts.map(show=>'<label><input type="checkbox" name="show" value="'+esc(show.spotify_uri)+'" '+(ids.includes(show.spotify_uri)?'checked':'')+'>'+esc(show.name)+'</label>').join('')+'</div>';
}
function wizard() {
  const seq=sequence(), index=seq.indexOf(step), slot=slots().find(row=>row.key===step);
  let title='', desc='', content='', footer=true;
  if (step==='mode') {
    title='What should your playlist include?'; footer=false;
    content=option('Songs only','music','songs_only','mode')+option('Songs and podcasts','mic','mix','mode');
  } else if(step==='count') {
    title='How many items?'; desc='Count songs and podcast episodes together.';
    content=field('Items','count',draft.count,'number','min="1" max="100" required');
  } else if(step==='layout') {
    title='Choose the layout'; footer=false;
    content=option('Generic layout','refresh','generic','layout',false,'An episode, then a set of songs, on repeat')+option('Custom layout','list','custom','layout',false,'Choose each slot yourself');
  } else if(step==='gap') {
    title='How many songs between episodes?';
    content=field('Songs between episodes','gap',draft.gap,'number','min="1" max="100" required');
  } else if(step==='slots') {
    const count=slots().length;
    title=count===draft.count?'Your item order':'What goes in slot '+(count+1)+'?';
    desc=count+' of '+draft.count+' slots filled.';
    if(count<draft.count) {
      footer=false;
      content=option('Song','music','song','slot')+option('Podcast','mic','podcast','slot')+
        (count>0?option('Fill x with songs','list','fill_songs','slot'):'');
    } else content='<ol class="review">'+slots().map(row=>'<li>'+esc(row.type)+'</li>').join('')+'</ol>';
  } else if(step==='fill_songs') {
    const remaining=draft.count-slots().length;
    title='How many slots should be filled with songs?';
    desc='Choose a number up to '+remaining+', or fill all remaining slots.';
    content=field('Number of slots','fillCount',remaining,'number','min="1" max="'+remaining+'" required')+
      '<label><input type="checkbox" name="fillRest"> Fill the rest of the playlist with songs</label>';
  } else if(step==='song'||slot?.type==='song') {
    const config=step==='song'?draft.song:(draft.custom[step]||{sources:[{source_type:'catalog',inputs:''}]});
    title=step==='song'?'Where should the songs come from?':'Choose song sources for slot '+(slots().indexOf(slot)+1);
    desc='Select one or more sources, or continue with saved songs.';
    const hints={playlist:browserOnly?'Saved demo playlist names':'Spotify playlist links',genre:'Genres',similar_song:'Seed songs in playlist order (title, title — artist, or Spotify link)',similar_artist:'Seed artists (names or Spotify links)',artist:'Specific artists (names or Spotify links)'};
    content='<div class="check-list">'+sources.map(([key,label])=>{
      const selected=config.sources.find(source=>source.source_type===key);
      return '<label><input type="checkbox" name="source" value="'+key+'" '+(selected?'checked':'')+'>'+esc(label)+'</label>'+
        '<div data-source-field="'+key+'" '+(selected?'':'hidden')+'>'+field(hints[key],'inputs_'+key,selected?.inputs,'text','placeholder="Separate entries with commas"')+'</div>';
    }).join('')+'</div>';
  } else if(step==='shows'||slot?.type==='podcast') {
    title=step==='shows'?'Which podcasts should we use?':'Choose podcasts for slot '+(slots().indexOf(slot)+1);
    desc='Choose one or more shows from your catalog.';
    content=showChoices(step==='shows'?draft.shows:(draft.custom[step]?.shows||[]));
  } else if(step==='name') {
    title='Name your playlist'; content=field('Playlist name','name',draft.name,'text','maxlength="100" required placeholder="e.g. Morning Rotation"');
  } else if(step==='description') {
    title='Add a description';
    content='<label class="field">Description<select id="description-mode" name="descriptionMode">'+
      [['empty','Leave empty'],['custom','Write my own'],['generated','Generate a description']].map(([key,label])=>'<option value="'+key+'" '+(draft.descriptionMode===key?'selected':'')+'>'+label+'</option>').join('')+
      '</select></label><label class="field" id="description-text" '+(draft.descriptionMode==='custom'?'':'hidden')+'>Your description<textarea name="description" rows="3" maxlength="300">'+esc(draft.description)+'</textarea></label>';
  } else {
    title='Review your playlist'; desc=state.live?'This will create a private playlist in Spotify.':'This will save a demo playlist in this browser.';
    content='<div class="review"><h3>'+esc(draft.name)+'</h3><p class="subtle">'+draft.count+' items · '+slots().filter(s=>s.type==='song').length+' songs · '+slots().filter(s=>s.type==='podcast').length+' episodes</p>'+
      (descriptionText()?'<p class="subtle">'+esc(descriptionText())+'</p>':'')+'<ol>'+slots().map(s=>'<li>'+esc(s.type==='song'?'Song':'Podcast episode')+'</li>').join('')+'</ol></div>';
  }
  return '<form id="wizard" class="wizard"><div class="wizard-intro"><span>Generate a Playlist</span><span>Step '+(index+1)+' of '+seq.length+'</span></div>'+
    meter(Math.round((index+1)*100/seq.length))+'<h1>'+esc(title)+'</h1>'+(desc?'<p class="subtle">'+esc(desc)+'</p>':'')+
    messages()+'<div class="fields">'+content+'</div><div class="footer-actions">'+action(index>0?'Back':'Back to menu','link-button','type="button" data-act="back"','back')+
    (footer?action(step==='review'?'Create playlist':'Continue','primary','type="submit"','arrow'):'')+'</div></form>';
}
function descriptionText() {
  if(draft.descriptionMode==='custom') return draft.description;
  if(draft.descriptionMode==='generated') return draft.mode==='songs_only'?'A selection from my Playlist Studio song catalog.':'Songs and podcast episodes brought together in Playlist Studio.';
  return '';
}
function scheduledDate(value) {
  return new Intl.DateTimeFormat(undefined,{
    timeZone:schedule.timezone,dateStyle:'medium',timeStyle:'short'
  }).format(new Date(value));
}
function updatePage() {
  const eligible=state.playlists.filter(p=>p.status==='complete'&&!p.test_fixture&&!('pending_deletion' in p)&&Boolean(p.demo)!==state.live);
  const next=schedule.enabled&&schedule.next_run
    ? 'Next update: '+scheduledDate(schedule.next_run)+' · '+schedule.timezone.replaceAll('_',' ')
    : 'Automatic updates are off.';
  const last=schedule.last_run?'Last run: '+scheduledDate(schedule.last_run)+' · '+schedule.last_message:'';
  return '<section class="wizard"><span class="mini-art">'+icon('refresh')+'</span><h1>Update Playlists</h1><p class="subtle">Refresh saved playlists using their original song and podcast sources.</p><p class="notice">'+eligible.length+' playlist'+(eligible.length===1?'':'s')+' ready to refresh.</p><div class="footer-actions">'+menu()+action('Start update','primary','data-act="start-update"','refresh')+'</div></section>'+
    (browserOnly?'<section class="wizard schedule-card"><h2>Automatic updates</h2><p class="subtle">Scheduled runs require the server edition. Use Start update to refresh a demo playlist in this browser.</p></section>':'<section class="wizard schedule-card"><h2>Automatic updates</h2><p class="subtle">Runs daily on this app’s host, even with this tab closed. The separate Codex schedule is managed in Codex.'+
      (!state.live?' Demo runs refresh demo playlists.':'')+'</p>'+
    '<form id="schedule-form"><label class="schedule-toggle"><input type="checkbox" name="enabled" '+(schedule.enabled?'checked':'')+'> Enable daily updates</label>'+
    '<div class="schedule-fields">'+field('Time','time',schedule.time||'05:00','time','required')+
    field('Timezone','timezone',schedule.timezone||'Pacific/Honolulu','text','list="schedule-timezones" required autocomplete="off" spellcheck="false"')+
    '<datalist id="schedule-timezones">'+timezones.map(zone=>'<option value="'+esc(zone)+'"></option>').join('')+'</datalist></div>'+
    '<p class="schedule-next subtle" role="status">'+esc(next)+'</p>'+
    (last?'<p class="subtle">'+esc(last)+'</p>':'')+
    (schedule.last_issues?.length?'<ul class="subtle">'+schedule.last_issues.map(issue=>'<li>'+esc(issue)+'</li>').join('')+'</ul>':'')+
    '<div class="footer-actions end">'+action('Save schedule','primary','type="submit"')+'</div></form></section>');
}

function runPage() {
  const running=job.status==='running', failed=job.status==='error', result=job.result||{};
  const detail=[...(result.changed||[]).map(item=>item.name+' · '+item.items+' replaced'),...(result.unchanged||[]).map(item=>item.name+' · Unchanged'),...(result.issues||[])];
  const link=safeLink(result.playlist?.spotify_url);
  return '<section class="run-card"><span class="mini-art">'+icon(job.kind==='generate'?'spark':'refresh')+'</span><h1>'+esc(running?(job.kind==='generate'?'Building your playlist':'Updating your playlists'):failed?'Run paused':job.kind==='generate'?'Playlist ready':'Update complete')+'</h1>'+
    '<p class="'+(failed?'error':'job-status')+'" role="status">'+esc(result.message||job.message)+'</p>'+meter(job.progress)+
    (detail.length?'<ul class="result-list">'+detail.map(line=>'<li>'+esc(line)+'</li>').join('')+'</ul>':'')+
    (link?'<a class="summary-link" href="'+esc(link)+'" target="_blank" rel="noopener">Open in Spotify '+icon('external')+'</a>':'')+
    (!running?'<div class="footer-actions">'+menu()+(failed&&job.kind==='generate'?action('Return to draft','primary','data-act="return-draft"','back'):action('View playlists','primary','data-nav="playlists"','arrow'))+'</div>':'')+'</section>';
}
function dialog() {
  if(!modal) return '';
  if(modal==='delete') {
    const playlist=state.playlists.find(p=>p.spotify_playlist_id===deleteId);
    if(!playlist) return '';
    return '<div class="dialog-backdrop"><section class="dialog-body" role="dialog" aria-modal="true" aria-label="Confirm playlist deletion"><h2>Delete '+esc(playlist.name)+'?</h2><p class="subtle">'+
      (state.live?'This removes it from your Spotify library and deletes its Studio memory record. Other listeners may retain access.':'This deletes the saved demo playlist.')+'</p>'+messages()+
      '<div class="footer-actions">'+action('Cancel','secondary','data-act="close"')+action('Confirm deletion','primary','data-act="delete-confirm"','trash')+'</div></section></div>';
  }
  if(modal==='connect') return '<div class="dialog-backdrop"><section class="dialog-body" role="dialog" aria-modal="true" aria-label="Spotify connection"><h2>Spotify connection</h2><p class="subtle">'+
    (state.live?'Your live Spotify account is connected.':'Demo mode lets you create and refresh sample playlists without sending changes to Spotify.')+'</p>'+
    (browserOnly?'<p class="notice">Your demo changes are saved in this browser. Live Spotify access requires the server edition.</p>':!state.configured?'<p class="notice">Live Spotify access needs a Spotify app client ID, client secret, and redirect URL in the app’s server settings.</p>':'')+
    '<div class="footer-actions">'+action('Close','secondary','data-act="close"')+
    (state.live?action('Disconnect','primary','data-act="disconnect"'):state.configured?'<a class="primary" href="/auth/connect">Connect Spotify</a>':'')+'</div></section></div>';
  const song=modal==='song';
  return '<div class="dialog-backdrop"><form class="dialog-body" role="dialog" aria-modal="true" aria-label="Add catalog item" id="add-form"><h2>Add '+(song?'a song':'a podcast')+'</h2>'+
    '<p class="subtle">'+(song?'Save a track and the details you use to find it.':'Save a Spotify show to use in playlist drafts.')+'</p>'+messages()+'<div class="fields">'+
    field('Spotify link or URI','url','','text','required placeholder="https://open.spotify.com/…"')+
    field('Title','name','','text',state.live?'placeholder="Fetched from Spotify if left empty"':'required')+
    (song?field('Artists','artists','','text','placeholder="Separate names with commas"')+field('Genres','genres','','text','placeholder="Indie pop, jazz"')+
      field('Moods','moods','','text','placeholder="Calm, upbeat"')+field('Tempo (optional)','bpm','','number','min="1" max="400" step="0.1"')+
      '<label class="field">Notes (optional)<textarea name="notes" rows="2" maxlength="500"></textarea></label>':field('Publisher (optional)','publisher'))+
    '</div><div class="footer-actions">'+action('Cancel','secondary','type="button" data-act="close"')+action(song?'Save song':'Save podcast','primary','type="submit"')+'</div></form></div>';
}
function render() {
  const views={home,generate:wizard,update:updatePage,playlists,delete:deletePage,songs:catalog,podcasts:catalog,run:runPage};
  root.innerHTML=shell((page!=='generate'&&!modal?messages():'')+views[page]())+dialog();
}
async function api(path, body) {
  if(browserOnly) return (await browserAPI).browserApi(path,body);
  const response=await fetch(path,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  const data=await response.json();
  if(!response.ok) throw new Error(data.error||'The app could not finish this request.');
  return data;
}
async function load() {
  const [loaded, timing]=await Promise.all([api('/api/state'),api('/api/schedule')]);
  state=loaded;
  schedule=timing.schedule;
  timezones=timing.timezones;
}
async function navigate(dest) {
  page=dest; error=''; notice=''; filter=''; modal='';
  if(dest==='generate'){draft=startDraft();step='mode';}
  if(['home','playlists','delete','update'].includes(dest)) {
    try {state=await api('/api/state');}
    catch(err) {if(page===dest) error=err.message;}
    if(page!==dest) return;
  }
  if(dest==='update') {
    root.innerHTML=shell('<p class="subtle" role="status">Loading update settings…</p>');
    try {
      const timing=await api('/api/schedule');
      schedule=timing.schedule;
      timezones=timing.timezones;
    } catch(err) { if(page===dest) error=err.message; }
    if(page!==dest) return;
  }
  render(); window.scrollTo(0,0);
}
function nextStep() {const seq=sequence(); step=seq[seq.indexOf(step)+1]||'review';error='';render();}
function backStep() {
  if(step==='fill_songs'){step='slots';error='';render();return;}
  if(step==='slots'&&draft.choices.length){draft.choices.pop();render();return;}
  const seq=sequence(), index=seq.indexOf(step);
  if(index<1){navigate('home');return;}
  step=seq[index-1];error='';render();
}
function bodyForDraft() {
  return {count:draft.count,layout:draft.mode==='songs_only'?'songs_only':draft.layout,gap:draft.gap,
    choices:draft.choices,name:draft.name,description:descriptionText(),
    slots:slots().map(slot=>{
      if(slot.type==='podcast') return {shows:slot.key==='shows'?draft.shows:draft.custom[slot.key].shows};
      const config=slot.key==='song'?draft.song:draft.custom[slot.key];
      return {sources:config.sources.map(source=>({source_type:source.source_type,inputs:csv(source.inputs)}))};
    })};
}
async function startJob(kind, body={}) {
  if(job?.status==='running') return;
  job={kind,status:'running',progress:0,message:'Preparing the workspace'};
  page='run';error='';notice='';render();
  try {
    const {id}=await api('/api/'+kind,body);
    while(true) {
      const result=await api('/api/jobs/'+id);
      if(result.status!=='running') {
        try { await load(); }
        catch { notice='The result is available, but the catalog could not be refreshed.'; }
        job={kind,...result};render();
        break;
      }
      job={kind,...result};render();
      await new Promise(resolve=>setTimeout(resolve,320));
    }
  } catch (err) {
    job={...job,status:'error',message:err.message};render();
  }
}
root.addEventListener('click',async event=>{
  const target=event.target.closest('[data-nav],[data-act],[data-select]');
  if(!target) return;
  event.preventDefault();
  if(job?.status==='running' || deletionBusy) return;
  const {nav,act,select,value}=target.dataset;
  if(nav){navigate(nav);return;}
  if(select==='mode'){draft.mode=value;draft.layout='';draft.choices=[];draft.custom={};nextStep();return;}
  if(select==='layout'){draft.layout=value;draft.choices=[];draft.custom={};nextStep();return;}
  if(select==='slot'){if(value==='fill_songs') step='fill_songs'; else draft.choices.push(value);render();return;}
  if(act==='back'){backStep();return;}
  if(act==='confirm-delete'){deleteId=target.dataset.id;modal='delete';error='';render();return;}
  if(act==='delete-confirm'){
    deletionBusy=true;target.disabled=true;
    try {
      const result=await api('/api/delete',{id:deleteId});
      modal='';deleteId='';error='';notice=result.message;
      try {await load();} catch {notice+=' Refresh the catalog to see the latest state.';}
      render();
    } catch(err) {
      error=err.message;
      try {await load();} catch {}
      if(!state.playlists.some(p=>p.spotify_playlist_id===deleteId)){modal='';deleteId='';}
      render();
    } finally {deletionBusy=false;}
    return;
  }
  if(act==='add'){modal=page==='songs'?'song':'podcast';error='';render();document.querySelector('#add-form input')?.focus();return;}
  if(act==='close'){modal='';error='';render();return;}
  if(act==='connect'){modal='connect';render();return;}
  if(act==='disconnect'){await api('/api/disconnect',{});await load();navigate('home');return;}
  if(act==='start-update'){startJob('update');return;}
  if(act==='return-draft'){page='generate';step='review';render();}
});
root.addEventListener('change',event=>{
  if(event.target.name==='source') {
    const field=document.querySelector('[data-source-field="'+event.target.value+'"]');
    if(field) field.hidden=!event.target.checked;
  }
  if(event.target.id==='description-mode') document.querySelector('#description-text').hidden=event.target.value!=='custom';
});
root.addEventListener('input',event=>{
  if(event.target.id==='catalog-search'){filter=event.target.value;document.querySelector('#catalog-rows').innerHTML=catalogRows();}
});
root.addEventListener('submit',async event=>{
  event.preventDefault();
  const form=new FormData(event.target);
  if(event.target.id==='schedule-form'){
    targetBusy(event.target,true);
    try {
      const result=await api('/api/schedule',{enabled:form.has('enabled'),time:form.get('time'),timezone:form.get('timezone').trim()});
      schedule=result.schedule;notice='Schedule saved.';error='';render();
    } catch (err) {
      const warning=event.target.querySelector('.error')||document.createElement('p');
      warning.className='error';warning.setAttribute('role','alert');warning.textContent=err.message;
      if(!warning.parentNode) event.target.querySelector('.footer-actions').before(warning);
      targetBusy(event.target,false);
    }
    return;
  }
  if(event.target.id==='add-form'){
    const payload=Object.fromEntries(form);
    for(const key of ['artists','genres','moods']) payload[key]=csv(payload[key]);
    targetBusy(event.target,true);
    try {
      await api('/api/catalog/'+modal,payload);await load();notice=modal==='song'?'Song saved.':'Podcast saved.';modal='';error='';render();
    } catch(err) {
      const warning=event.target.querySelector('.error')||document.createElement('p');
      warning.className='error';warning.setAttribute('role','alert');warning.textContent=err.message;
      if(!warning.parentNode) event.target.querySelector('.fields').before(warning);
      targetBusy(event.target,false);
    }
    return;
  }
  const slot=slots().find(row=>row.key===step);
  if(step==='fill_songs'){
    const remaining=draft.count-slots().length, count=form.has('fillRest')?remaining:Number(form.get('fillCount'));
    if(!Number.isInteger(count)||count<1||count>remaining){inlineError('Choose a valid number of remaining slots.');return;}
    draft.choices.push({type:'fill_songs',count});step='slots';error='';render();return;
  }
  if(step==='count'){draft.count=Number(form.get('count'));draft.choices=[];draft.custom={};}
  if(step==='gap') draft.gap=Number(form.get('gap'));
  if(step==='song'||slot?.type==='song') {
    const selected=form.getAll('source').map(source_type=>({source_type,inputs:form.get('inputs_'+source_type)||''}));
    if(!selected.length) selected.push({source_type:'catalog',inputs:''});
    if(selected.some(source=>source.source_type!=='catalog'&&!csv(source.inputs).length)) {
      inlineError('Enter names or links for each selected source.');return;
    }
    if(step==='song') draft.song={sources:selected};
    else draft.custom[step]={sources:selected};
  }
  if(step==='shows'||slot?.type==='podcast') {
    const shows=form.getAll('show');
    if(!shows.length){inlineError('Choose at least one podcast.');return;}
    if(step==='shows') draft.shows=shows;
    else draft.custom[step]={shows};
  }
  if(step==='name'){
    draft.name=form.get('name').trim();
    if(!draft.name){inlineError('Enter a playlist name.');return;}
  }
  if(step==='description'){draft.descriptionMode=form.get('descriptionMode');draft.description=form.get('description').trim();}
  if(step==='review'){startJob('generate',bodyForDraft());return;}
  nextStep();
});
function inlineError(message) {
  const form=document.querySelector('#wizard');
  const warning=form.querySelector('.error')||document.createElement('p');
  warning.className='error';warning.setAttribute('role','alert');warning.textContent=message;
  if(!warning.parentNode) form.querySelector('.fields').before(warning);
}
function targetBusy(form,busy){form.querySelector('button[type=submit]').disabled=busy;}
async function refreshLibrary() {
  if(document.hidden || modal || deletionBusy || job?.status==='running' ||
     !['home','playlists','delete'].includes(page)) return;
  try {
    const latest=await api('/api/state');
    if(modal || deletionBusy || job?.status==='running' ||
       !['home','playlists','delete'].includes(page)) return;
    const changed=JSON.stringify(state.playlists)!==JSON.stringify(latest.playlists) || state.live!==latest.live;
    state=latest;
    if(changed) render();
  } catch {}
}
document.addEventListener('visibilitychange',refreshLibrary);
window.addEventListener('storage',refreshLibrary);
setInterval(refreshLibrary,60000);
document.addEventListener('keydown',event=>{if(event.key==='Escape'&&modal&&!deletionBusy){modal='';render();}});
if('serviceWorker'in navigator&&window.isSecureContext) navigator.serviceWorker.register('./sw.js').catch(()=>{});
try {
  await load();
  const auth=new URLSearchParams(location.search).get('auth');
  if(auth==='connected') notice='Spotify connected.';
  if(auth==='failed') error='Spotify could not sign you in. Check the redirect URL and account access.';
  if(auth==='setup') modal='connect';
  if(auth) history.replaceState({},'',location.pathname);
  render();
} catch(err) {root.textContent=err.message;}
