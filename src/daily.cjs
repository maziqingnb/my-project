// Freeze the first daily selection and first qualifying strong pick independently.
// Use the browser's actual selector; do not derive historical winners from results.
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const {choose} = require('../docs/daily.js');
const DAY = 86400000;
const beijingDate = now => new Date(now+8*3600000).toISOString().slice(0,10);
function freeze(m, now) {
  const {fixture_key,home,away,kickoff,competition,competition_name,market,side,pick,
    score,confidence,water,at,strong,review,official,fresh}=m;
  return {fixture_key,home,away,kickoff,competition,competition_name,market,side,pick,
    score,confidence,water:[...water],quote_at:new Date(at).toISOString(),strong,review,
    official,fresh,published_at:new Date(now).toISOString()};
}
function record(previous, feeds, now=Date.now()) {
  if (!Array.isArray(previous?.days)) throw Error('Invalid daily archive');
  const key=beijingDate(now);
  const days=previous.days.filter(x=>x.date>=beijingDate(now-29*DAY)).map(x=>({...x}));
  if (days.some(d=>d.date>key) || Date.parse(previous.generated_at)>now) return previous;
  const {leader}=choose(feeds, now);
  let today=days.find(d=>d.date===key);
  if(!today){today={date:key,first:null,first_strong:null};days.unshift(today);}
  if(leader){
    if(!today.first)today.first=freeze(leader,now);
    if(leader.strong && !today.first_strong)today.first_strong=freeze(leader,now);
  }
  if(JSON.stringify(days)===JSON.stringify(previous.days))return previous;
  return {generated_at:new Date(now).toISOString(),days};
}
function refresh(dir) {
  const file=path.join(dir,'daily.json');
  const read=name=>JSON.parse(fs.readFileSync(path.join(dir,name+'.json'),'utf8').replace(/^\uFEFF/,''));
  const before=fs.existsSync(file)?read('daily'):{days:[]};
  const feeds={latest:read('latest'),team_analysis:read('team_analysis')};
  for (const name of ['joint','live','market_model']) if(fs.existsSync(path.join(dir,name+'.json')))feeds[name]=read(name);
  const after=record(before,feeds);
  if(after!==before){
    const tmp=file+'.tmp-'+process.pid;
    fs.writeFileSync(tmp, JSON.stringify(after,null,2)+'\n',{flag:'wx'});
    fs.renameSync(tmp,file);
  }
  return after.days[0];
}
module.exports={record,refresh};
if(require.main===module){const day=refresh(process.argv[2]||path.join(__dirname,'../docs/reports'));console.log('[daily]',day.date,'leader:',!!day.first,'strong:',!!day.first_strong);}
