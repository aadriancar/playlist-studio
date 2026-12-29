/* Local-only API for the public GitHub Pages demo. */
const key = 'playlist-studio-public-v1:' + location.pathname.replace(/index\.html$/, '');
const jobs = new Map();
const read = () => JSON.parse(localStorage.getItem(key));
const write = state => localStorage.setItem(key, JSON.stringify(state));
const normalize = value => String(value || '').trim().toLowerCase();
const credited = (track, name, uri) => (track.artists || []).some(artist =>
  uri ? artist.spotify_uri === uri : normalize(artist.name) === normalize(name));
const random = () => crypto.randomUUID().replaceAll('-', '').slice(0, 22);
let initialization;

async function ready() {
  if (read()) return;
  initialization ??= (async () => {
    const response = await fetch(new URL('./demo_catalog.json', import.meta.url));
    if (!response.ok) throw new Error('The public demo catalog could not be loaded.');
    const sample = await response.json();
    if (!read()) write(sample);
  })();
  await initialization;
}

function spotifyId(input, type) {
  const value = String(input || '').trim();
  const prefix = 'spotify:' + type + ':';
  let id = value.startsWith(prefix) ? value.slice(prefix.length) : value;
  if (value.startsWith('https://')) {
    const url = new URL(value);
    const path = url.pathname.split('/').filter(Boolean);
    id = url.host === 'open.spotify.com' && path.at(-2) === type ? path.at(-1) : '';
  }
  return /^[a-zA-Z0-9]{22}$/.test(id) ? id : null;
}

function add(state, kind, body) {
  const song = kind === 'song', type = song ? 'track' : 'show';
  const id = spotifyId(body.url, type), name = body.name?.trim();
  if (!id || !name) throw new Error('Enter a title and a valid Spotify ' + type + ' link or URI.');
  const uri = 'spotify:' + type + ':' + id;
  const group = song ? 'tracks' : 'podcasts', limit = song ? 500 : 50;
  const old = state[group].find(row => row.spotify_uri === uri);
  const record = {...old, name, spotify_uri:uri, spotify_url:'https://open.spotify.com/' + type + '/' + id};
  if (song) {
    record.spotify_track_id = id;
    if (body.artists?.length) record.artists = body.artists.map(name=>({name}));
    const categories = [...(body.genres || []).map(name=>({type:'genre', name})),
      ...(body.moods || []).map(name=>({type:'mood', name}))];
    const categoryKey = row=>row.type + ':' + normalize(row.name);
    record.categories = [...new Map([...(old?.categories || []), ...categories].map(row=>[categoryKey(row),row])).values()];
    if (body.bpm) {
      const bpm=Number(body.bpm);
      if (!(bpm > 0 && bpm <= 400)) throw new Error('Enter a tempo between 1 and 400 BPM.');
      record.bpm=bpm;
    }
    if (body.notes?.trim()) record.notes = body.notes.trim();
  } else {
    record.spotify_show_id = id;
    if (body.publisher?.trim()) record.publishers = [body.publisher.trim()];
  }
  if (old) {
    state[group] = state[group].map(row=>row === old ? record : row);
  } else {
    if (song && state[group].length >= limit) {
      const themes = new Set(record.categories.map(row=>row.type + ':' + normalize(row.name)));
      const sameTheme = state[group].findIndex(row=>(row.categories||[]).some(category=>themes.has(category.type + ':' + normalize(category.name))));
      if (sameTheme >= 0) state[group].splice(sameTheme, 1);
    }
    state[group] = [...state[group], record].slice(-limit);
  }
  return record;
}

function sourceInputs(config) {
  return (config.sources || [config]).flatMap(selection => {
    const type = selection.source_type || 'catalog';
    return type === 'catalog' ? [{type, name:'Saved songs'}] :
      (selection.inputs || []).map(name => ({type,name}));
  });
}

function findSeed(tracks, source) {
  const id = spotifyId(source.name, 'track'), [title, artist] = source.name.split(' — ', 2);
  const matches = tracks.filter(track => id ? track.spotify_track_id === id :
    normalize(track.name) === normalize(title) && (!artist || credited(track, artist)));
  if (matches.length !== 1) throw new Error('Add or identify the seed song in your catalog first: ' + source.name);
  return matches[0];
}

function matchSong(state, track, source) {
  const name = normalize(source.name);
  if (source.type === 'catalog') return true;
  if (source.type === 'genre') return (track.categories || []).some(row=>row.type==='genre'&&normalize(row.name)===name);
  if (source.type === 'artist') {
    const id=spotifyId(source.name,'artist');
    return credited(track, source.name, id && 'spotify:artist:'+id);
  }
  if (source.type === 'playlist') {
    const playlist=state.playlists.find(row=>normalize(row.name)===name||row.spotify_uri===source.name);
    return playlist?.items.some(row=>row.spotify_uri===track.spotify_uri);
  }
  if (source.type === 'similar_artist') {
    const id=spotifyId(source.name,'artist');
    return credited(track, source.name, id&&'spotify:artist:'+id) || (track.sources||[]).some(row=>
      row.type==='similar_artist'&&(id?row.spotify_uri==='spotify:artist:'+id:normalize(row.name)===name));
  }
  if (source.type === 'similar_song') {
    const seed=state.tracks.find(row=>row.spotify_uri===source.spotify_uri);
    return (track.sources||[]).some(row=>row.type==='similar_song'&&row.spotify_uri===source.spotify_uri) ||
      (seed?.artists||[]).some(artist=>credited(track,artist.name,artist.spotify_uri));
  }
  return false;
}

function song(state, sources, used) {
  const seeds = state.tracks.filter(track=>track.playability_status!=='NOT_PLAYABLE'&&sources.some(row=>matchSong(state,track,row)));
  let candidates = seeds.filter(track=>!used.has(track.spotify_uri));
  if (!candidates.length) {
    const uris = new Set(seeds.map(track=>track.spotify_uri));
    const artists = new Set(seeds.flatMap(track=>(track.artists||[]).map(row=>normalize(row.name))));
    const tags = new Set(seeds.flatMap(track=>(track.categories||[])
      .filter(row=>['genre','mood'].includes(row.type)).map(row=>row.type+':'+normalize(row.name))));
    candidates = state.tracks.filter(track=>!used.has(track.spotify_uri)&&track.playability_status!=='NOT_PLAYABLE'&&(
      (track.sources||[]).some(row=>row.type==='similar_song'&&uris.has(row.spotify_uri))||
      (track.artists||[]).some(row=>artists.has(normalize(row.name)))||
      (track.categories||[]).some(row=>tags.has(row.type+':'+normalize(row.name)))
    ));
  }
  const item = candidates[Math.floor(Math.random()*candidates.length)];
  if (item) return songItem(item,sources);
}

function songItem(item,sources) {
  const {name,spotify_uri,spotify_url}=item;
  return {type:'song',name,spotify_uri,spotify_url,song_sources:sources};
}

function podcast(state, showUris, used) {
  const shows = state.podcasts.filter(show=>showUris.includes(show.spotify_uri));
  const choices = shows.map(show=>({show, episode:show.latest_episode || {
    name:show.name+' · Demo episode',spotify_uri:'spotify:episode:'+show.spotify_show_id,
  }})).filter(({episode})=>!used.has(episode.spotify_uri));
  choices.sort((a,b)=>(b.episode.release_date||'').localeCompare(a.episode.release_date||''));
  if (!choices.length) return;
  const {show,episode}=choices[0];
  return {type:'podcast',...episode,show_uri:show.spotify_uri,show_name:show.name,
    podcast_shows:shows.map(row=>({name:row.name,spotify_uri:row.spotify_uri}))};
}

function slots(body) {
  if (!Number.isInteger(body.count)||body.count<1||body.count>100) throw new Error('Choose 1 to 100 playlist items.');
  if (body.layout==='songs_only') return Array(body.count).fill('song');
  if (body.layout==='generic'&&Number.isInteger(body.gap)&&body.gap>=1) {
    return Array.from({length:body.count}, (_,i)=>i%(body.gap+1)?'song':'podcast');
  }
  if(body.layout==='custom'){
    const result=[];
    for(const choice of body.choices||[]){
      if(choice==='fill_rest_with_songs'&&result.length>0&&result.length<body.count){
        result.push(...Array(body.count-result.length).fill('song'));
      }else if(choice?.type==='fill_songs'&&result.length>0&&Number.isInteger(choice.count)&&choice.count>0&&choice.count<=body.count-result.length){
        result.push(...Array(choice.count).fill('song'));
      }else if(['song','podcast'].includes(choice)&&result.length<body.count) result.push(choice);
      else throw new Error('Choose a valid slot type.');
    }
    return result;
  }
  throw new Error('Choose a valid playlist layout.');
}

async function generate(body, report) {
  const state=read(), order=slots(body), name=body.name?.trim();
  if(!name||order.length!==body.count||body.slots?.length!==body.count) throw new Error('Complete the playlist draft.');
  const groups = new Map(), positions = new Map(), reserved = new Map(), used = new Set(), items=[];
  order.forEach((type,index)=>{
    if(type!=='song') return;
    const config=body.slots[index], key=JSON.stringify(config);
    if(!groups.has(key)) groups.set(key,{sources:sourceInputs(config),positions:[]});
    const group=groups.get(key);
    group.positions.push(index);
    positions.set(index,group.sources);
  });
  for(const {sources,positions: indexes} of groups.values()){
    let index=0;
    for(const source of sources.filter(row=>row.type==='similar_song')){
      const track=findSeed(state.tracks,source);
      source.spotify_uri=track.spotify_uri;
      if(used.has(track.spotify_uri)) continue;
      if(index>=indexes.length) throw new Error('Add more song slots for the selected seed songs.');
      reserved.set(indexes[index++],songItem(track,sources));
      used.add(track.spotify_uri);
    }
  }
  for(const [index,type] of order.entries()){
    report(5+Math.floor(85*index/order.length),'Finding item '+(index+1)+' of '+order.length);
    const item=type==='song' ? reserved.get(index)||song(state,positions.get(index),used)
      : podcast(state,body.slots[index].shows||[],used);
    if(!item) throw new Error('Slot '+(index+1)+' needs another eligible '+type+'. Try more demo sources.');
    items.push({...item,position:index+1});
    used.add(item.spotify_uri);
    await new Promise(resolve=>setTimeout(resolve,Math.min(100,1000/order.length)));
  }
  const playlist={name,description:body.description||'',items,layout:body.layout,
    spotify_playlist_id:random(),created_by:'playlist-studio',confirmed_item_count:items.length,status:'complete',demo:true};
  const latest=read();
  latest.playlists.push(playlist);
  write(latest);
  return {playlist,message:'Created '+name+' with '+items.length+' items.'};
}

async function update(report) {
  const state=read(), changed=[], unchanged=[], issues=[];
  const playlists=state.playlists.filter(row=>row.demo&&row.status==='complete'&&!row.test_fixture&&!('pending_deletion' in row));
  issues.push(...state.playlists.filter(row=>row.demo&&!row.test_fixture&&('pending_deletion' in row))
    .map(row=>row.name+': deletion is pending; resolve it before refreshing.'));
  for(const [index,playlist] of playlists.entries()){
    report(Math.round(90*index/playlists.length),'Refreshing '+playlist.name);
    const previous=playlist.items, chosen=new Set(), chosenEpisodes=new Set();
    let count=0;
    let collision=false;
    playlist.items=previous.map((item,i)=>{
      const itemExclusions=new Set(previous.slice(i+1).filter(row=>row.type==='podcast').map(row=>row.spotify_uri));
      for(const uri of chosenEpisodes) itemExclusions.add(uri);
      const replacement=item.type==='song'?song(state,item.song_sources||[],chosen):
        podcast(state,(item.podcast_shows||[]).map(show=>show.spotify_uri),itemExclusions);
      if(!replacement) issues.push(playlist.name+': kept slot '+(i+1)+'; no eligible replacement');
      const result={...item,...replacement};
      if(item.type==='song'&&chosen.has(result.spotify_uri)) collision=true;
      if(item.type==='song') chosen.add(result.spotify_uri);
      else chosenEpisodes.add(result.spotify_uri);
      if(item.spotify_uri!==result.spotify_uri) count++;
      return result;
    });
    if(collision){
      playlist.items=playlist.items.map((item,i)=>item.type==='song'?previous[i]:item);
      count=playlist.items.filter((item,i)=>item.spotify_uri!==previous[i].spotify_uri).length;
      issues.push(playlist.name+': kept songs to avoid duplicate tracks');
    }
    (count?changed:unchanged).push({name:playlist.name,items:count});
    await new Promise(resolve=>setTimeout(resolve,180));
  }
  const latest=read();
  latest.playlists=latest.playlists.map(row=>playlists.find(updated=>updated.spotify_playlist_id===row.spotify_playlist_id)||row);
  write(latest);
  return {message:playlists.length?'Updated '+changed.length+' playlist'+(changed.length===1?'':'s')+'.':'No playlists are eligible for refresh yet.',changed,unchanged,issues};
}

async function run(job, action) {
  try {
    const result=await action((progress,message)=>Object.assign(job,{progress,message}));
    Object.assign(job,{status:'done',progress:100,result});
  } catch(error) {
    Object.assign(job,{status:'error',message:error.message});
  }
}

export async function browserApi(path, body) {
  await ready();
  if(path==='/api/state') return {...read(),live:false,configured:false};
  if(path==='/api/schedule'&&body===undefined) return {schedule:{enabled:false},timezones:[]};
  if(path.startsWith('/api/jobs/')){
    const job=jobs.get(path.split('/').at(-1));
    if(!job) throw new Error('This demo run could not be found.');
    return {...job};
  }
  if(path==='/api/delete'&&body){
    const state=read();
    const matches=state.playlists.filter(p=>p.spotify_playlist_id===body.id);
    const p=matches[0];
    if(matches.length!==1 || typeof p.name!=='string' || !p.name.trim() || !p.demo || p.test_fixture || !['complete','in_progress'].includes(p.status) ||
       !/^[A-Za-z0-9]{22}$/.test(p.spotify_playlist_id) ||
       (p.spotify_uri!=null && p.spotify_uri!=='spotify:playlist:'+p.spotify_playlist_id) ||
       !(p.created_by==='playlist-studio' || (!('created_by' in p) &&
         (['songs_only','generic','custom'].includes(p.layout)||['songs_only','songs_and_podcasts'].includes(p.mode)))))
      throw new Error('This playlist is not eligible for deletion.');
    state.playlists=state.playlists.filter(row=>row!==p);
    write(state);
    return {message:'Removed '+p.name+' from Playlist Studio.'};
  }
  if(path.startsWith('/api/catalog/')&&body){
    const state=read();
    const record=add(state,path.split('/').at(-1),body);
    write(state);
    return {record};
  }
  if(["/api/generate","/api/update"].includes(path)&&body){
    if([...jobs.values()].some(job=>job.status==='running')) throw new Error('Wait for the current run to finish.');
    const id=random(), job={status:'running',progress:0,message:'Preparing the browser demo'};
    jobs.set(id,job);
    void run(job, report=>path==='/api/generate'?generate(body,report):update(report));
    return {id};
  }
  throw new Error('This action needs a hosted Playlist Studio server.');
}
