const test=require('node:test'),assert=require('node:assert/strict');
const {record}=require('../src/daily.cjs');
const now=Date.parse('2026-12-22T15:30Z'),hour=3600000;
function feed(id,score,strong=false){const game={fixture_key:id,sport:'football',competition:'epl',home:id,away:'test',kickoff:new Date(now+2*hour).toISOString()};const m={pick:'大球（3）',side:'over',market:'totals',score,confidence:strong?'strong':'watch',line:3,history:[{ts:new Date(now).toISOString(),over:.9,under:1}]};return {latest:{recommendations:strong?[{...game,...m}]:[]},team_analysis:{teams:[{matches:[{...game,totals:m}]}]}};}
test('first selection and first actual strong are independent frozen snapshots',()=>{
 const first=record({days:[]},feed('one',67),now);const changed=record(first,feed('two',68),now+5000);assert.equal(changed,first);const withStrong=record(changed,feed('three',79,true),now+8000);assert.equal(first.days[0].first_strong,null);assert.equal(withStrong.days[0].first.home,'one');assert.equal(withStrong.days[0].first_strong.home,'three');assert.equal(record(withStrong,feed('four',93,true),now+12000),withStrong);
});
test('Beijing midnight rolls to a new day, a later empty report cannot erase an earlier leader',()=>{
 const d=record({days:[]},feed('overnight',71,true),now);assert.equal(d.days[0].date,'2026-12-22');const updated=record(d,{},now+hour);assert.equal(updated.days[0].date,'2026-12-23');assert.equal(updated.days[0].first,null);assert.equal(updated.days[1].first.pick,'大球（3）');const next=record(updated,feed('next',68),now+hour+1000);assert.equal(next.days[0].first.home,'next');assert.equal(record(next,{},now+3*hour),next);assert.equal(record(next,{},now+31*24*hour).days.length,1);
});
