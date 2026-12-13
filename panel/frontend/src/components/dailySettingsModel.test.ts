import { describe, expect, it } from 'vitest'
import { compileDaily, dailyRows, jpDailyParams, jpDailyRows, scheduleFlagsOf, withRecommendedRuns } from './dailySettingsModel'
import type { WorkflowPreset, WorkflowNodeDef } from '../types'
const definitions = ['boot_emulator','login','signin','free_gift','practice','naihanka','forge','dismantle','synthesize','expedition','yosari','raid','task_rewards','inbox_supplies','inbox_scan','sugar'].map(type => ({type,label:type,desc:'',category:'chore',params:[]})) as WorkflowNodeDef[]
describe('日课分组执行', () => {
 it('合并项目编辑后编译与重开一致且不改原配置', () => {
  const preset: WorkflowPreset = {id:'builtin-daily',name:'日课',nodes:[
   {type:'signin',params:{}},
   {type:'free_gift',params:{}},
  ]}
  const rows = dailyRows(preset,definitions,'')
  const signin = rows.find(row=>row.id==='signin')!
  expect(signin.nodes.map(node=>node.type)).toEqual(['signin','free_gift'])
  signin.nodes[0]!.params = {touched:'yes'}
  const nodes = compileDaily(rows,[])
  expect(nodes.map(node=>node.type)).toEqual(['boot_emulator','login','signin','free_gift'])
  const reopened = dailyRows({...preset,nodes,daily_ui:{startTime:'',rows}},definitions,'')
  expect(reopened.find(row=>row.id==='signin')!.nodes.map(node=>node.type)).toEqual(['signin','free_gift'])
  expect(preset.nodes[0]!.params).toEqual({})
 })
 it('换期替换旧活动草稿，只保留部队和勾选状态，不修改保存源', () => {
  const preset: WorkflowPreset = {id:'builtin-daily',name:'日课',nodes:[],daily_ui:{startTime:'',rows:[
   {id:'activity',label:'当期活动',enabled:true,nodes:[{type:'raid',params:{team_no:'3',runs:20,map_no:4,auto_refill:true}}]},
  ]}}
  const defs = [...definitions,{type:'osaka',label:'大阪城',desc:'',category:'battle',params:[
   {key:'floors',type:'number',label:'次数',default:1},
   {key:'team_no',type:'select',label:'部队',default:'2'},
  ]}] as WorkflowNodeDef[]
  const row = dailyRows(preset,defs,['osaka']).find(r=>r.id==='activity')!
  expect(row.enabled).toBe(true)
  expect(row.nodes).toEqual([{type:'osaka',params:{floors:1,team_no:'3'}}])
  expect(preset.daily_ui!.rows[0]!.nodes[0]!.type).toBe('raid')
 })
 it('南瓜换期到百鬼夜行时保留勾选，不沿用旧部队和小判设置', () => {
  const pumpkin = {type:'pumpkin',params:{team_no:'3',runs:4,auto_refill:true}}
  const savedRow = {id:'activity',label:'当期活动',enabled:false,nodes:[pumpkin]}
  const preset: WorkflowPreset = {id:'builtin-daily',name:'日课',nodes:[],daily_ui:{startTime:'',rows:[savedRow]}}
  const defs = [...definitions,{type:'hyakki',label:'百鬼夜行',desc:'',category:'battle',params:[
   {key:'route',type:'select',label:'迎击路线',default:'低'},
   {key:'runs',type:'number',label:'出阵局数',default:1},
   {key:'auto_refill',type:'toggle',label:'是否补充手形',default:false},
  ]}] as WorkflowNodeDef[]
  const row = dailyRows(preset,defs,'hyakki').find(r=>r.id==='activity')!
  expect(row.enabled).toBe(false)
  expect(row.nodes).toEqual([{type:'hyakki',params:{route:'低',runs:1,auto_refill:false}}])
  expect(compileDaily([row],[]).map(n=>n.type)).toEqual(['boot_emulator','login'])
  expect(compileDaily([{...row,enabled:true}],[]).at(-1)).toEqual(row.nodes[0])
  expect(savedRow.nodes).toEqual([pumpkin])
 })
 it('旧日课已保存的百鬼夜行节点留在当期活动，不重复执行', () => {
  const node = {type:'hyakki',params:{route:'高',enemy:'甲',runs:5}}
  const preset: WorkflowPreset = {id:'builtin-daily',name:'日课',nodes:[node]}
  const rows = dailyRows(preset,definitions,'hyakki')
  expect(rows.find(r=>r.id==='activity')?.nodes).toEqual([node])
  expect(rows.some(r=>r.id==='custom')).toBe(false)
  expect(compileDaily(rows,[]).filter(n=>n.type==='hyakki')).toEqual([node])
 })
 it('换期保留自动活动的部队和还原开关', () => {
  const node = {type:'auto_activity',params:{team_no:'4',restore_formation:false}}
  const preset: WorkflowPreset = {id:'builtin-daily',name:'日课',nodes:[node]}
  const rows = dailyRows(preset,definitions,['edocastle'])
  expect(rows.find(r=>r.id==='activity')?.nodes).toEqual([node])
  expect(compileDaily(rows,[]).at(-1)).toEqual(node)
 })
 it('重开保留已保存的大阪城参数，活动信息未知时也不擅改', () => {
  const node = {type:'osaka',params:{team_no:'2',floors:60,target_floor:88,repair_threshold:'heavy'}}
  const preset: WorkflowPreset = {id:'builtin-daily',name:'日课',nodes:[node],daily_ui:{startTime:'',rows:[{id:'activity',label:'当期活动',enabled:false,nodes:[node]}]}}
  expect(dailyRows(preset,definitions,['osaka']).find(r=>r.id==='activity')).toEqual(preset.daily_ui!.rows[0])
  expect(dailyRows(preset,definitions,[]).find(r=>r.id==='activity')).toEqual(preset.daily_ui!.rows[0])
  expect(dailyRows(preset,definitions,['raid','osaka']).find(r=>r.id==='activity')).toEqual(preset.daily_ui!.rows[0])
 })
 it('无清单的旧活动也在原位置换期，不残留到其他步骤继续执行', () => {
  const preset: WorkflowPreset = {id:'builtin-daily',name:'日课',nodes:[{type:'raid',params:{team_no:'3',runs:20}}]}
  const rows = dailyRows(preset,definitions,'osaka')
  const compiled = compileDaily(rows,[])
  expect(compiled.map(n=>n.type)).toEqual(['boot_emulator','login','osaka'])
  expect(rows.some(r=>r.id==='custom')).toBe(false)
 })
 it('按约定顺序合并签到与锻刀，炼糖默认关闭', () => {
  const preset: WorkflowPreset = {id:'builtin-daily',name:'日课',nodes:[{type:'login',params:{}},{type:'free_gift',params:{}},{type:'forge',params:{times:7}}]}
  const rows = dailyRows(preset,definitions,'raid')
  expect(rows.map(r=>r.label)).toEqual(['签到','演练','内番','锻刀刀解','合成','指定远征','异去','当期活动','手入','任务奖励','领杂物箱','收件箱体检','炼糖'])
  expect(rows.find(r=>r.id==='sugar')?.enabled).toBe(false)
  expect(compileDaily(rows,[]).map(n=>n.type)).toEqual(['boot_emulator','login','signin','free_gift','forge','dismantle'])
  expect(preset.nodes[2]?.params.times).toBe(7)
 })
 it('旧清单的合成从其他步骤移到锻刀刀解后面，保留开关和参数', () => {
  const node = {type:'synthesize',params:{custom:'kept'}}
  const preset: WorkflowPreset = {id:'builtin-daily',name:'日课',nodes:[],daily_ui:{startTime:'20:00',rows:[
    {id:'forge',label:'锻刀刀解',enabled:true,nodes:[{type:'dismantle',params:{}}]},
    {id:'custom',label:'原有其他步骤',enabled:false,nodes:[node,{type:'snapshot',params:{}}]},
  ]}}
  const rows = dailyRows(preset,definitions,'raid')
  expect(rows.map(r=>r.id)).toEqual(['forge','synthesize','custom'])
  expect(rows[1]).toMatchObject({label:'合成',enabled:false,nodes:[node]})
  expect(rows[2]?.nodes.map(n=>n.type)).toEqual(['snapshot'])
  expect(preset.daily_ui?.rows[1]?.nodes).toHaveLength(2)
 })
 it('建议圈数强制补充手形，保留手动配置供恢复', () => {
  const manual = {type:'raid',params:{runs:3,auto_refill:false,team_no:'2'}}
  expect(withRecommendedRuns(manual,12).params).toEqual({runs:12,auto_refill:true,team_no:'2'})
  expect(manual.params).toEqual({runs:3,auto_refill:false,team_no:'2'})
  expect(() => withRecommendedRuns(manual,0)).toThrow()
 })
 it('定时预排开关缺省视为关，自动执行今日安排随旧配置保持关闭', () => {
  expect(scheduleFlagsOf(undefined)).toEqual({autoSchedule:false,autoExecutePlan:false})
  expect(scheduleFlagsOf({rows:[],startTime:'03:20'})).toEqual({autoSchedule:false,autoExecutePlan:false})
  expect(scheduleFlagsOf({rows:[],startTime:'03:20',autoSchedule:true})).toEqual({autoSchedule:true,autoExecutePlan:false})
  expect(scheduleFlagsOf({rows:[],startTime:'03:20',autoSchedule:true,autoExecutePlan:true})).toEqual({autoSchedule:true,autoExecutePlan:true})
  expect(scheduleFlagsOf({rows:[],startTime:'',autoSchedule:'yes',autoExecutePlan:1} as never)).toEqual({autoSchedule:false,autoExecutePlan:false})
 })
 it('旧异去参数转换为独立节点，清单与执行参数不共享引用', () => {
  const preset: WorkflowPreset = {id:'builtin-daily',name:'日课',nodes:[{type:'daily_sortie',params:{sortie_mode:'yosari',yosari_map_no:4,yosari_runs:8,team_no:'2'}}]}
  const rows = dailyRows(preset,definitions,'raid')
  const sortie = rows.find(r=>r.id==='yosari')!
  expect(sortie.enabled).toBe(true)
  expect(sortie.nodes[0]?.params).toMatchObject({loops:8,map_no:4,team_no:'2'})
  const compiled = compileDaily(rows,[])
  compiled.find(n=>n.type==='yosari')!.params.loops=1
  expect(sortie.nodes[0]?.params.loops).toBe(8)
 })
 it('旧强化训练参数转换为当期活动节点，难度圈数开关逐项映射', () => {
  const defs = [...definitions,{type:'kyouka',label:'强化训练',desc:'',category:'battle',params:[
   {key:'difficulty',type:'select',label:'难度',default:'3'},
   {key:'runs',type:'number',label:'圈数',default:1},
   {key:'auto_refill',type:'toggle',label:'自动补充令牌',default:false},
   {key:'stop_on_fatigue',type:'toggle',label:'疲劳到线收工',default:true},
  ]}] as WorkflowNodeDef[]
  const preset: WorkflowPreset = {id:'builtin-daily',name:'日课',nodes:[{type:'daily_sortie',params:{sortie_mode:'kyouka',kyouka_difficulty:'4',kyouka_runs:6,kyouka_auto_refill:true,team_no:'2'}}]}
  const rows = dailyRows(preset,defs,'kyouka')
  const activity = rows.find(r=>r.id==='activity')!
  expect(activity.enabled).toBe(true)
  expect(activity.nodes[0]?.type).toBe('kyouka')
  expect(activity.nodes[0]?.params).toMatchObject({difficulty:'4',runs:6,auto_refill:true,stop_on_fatigue:true})
  expect(rows.some(r=>r.id==='custom')).toBe(false)
  expect(preset.nodes[0]?.type).toBe('daily_sortie')
 })
 it('保留取消勾选项目的配置和其他自定义步骤', () => {
  const preset: WorkflowPreset = {id:'builtin-daily',name:'日课',nodes:[{type:'synthesize',params:{}}]}
  const rows = dailyRows(preset,definitions,'raid')
  expect(rows.find(r=>r.id==='synthesize')?.nodes[0]?.type).toBe('synthesize')
  const metadata = {...preset,daily_ui:{rows,startTime:'20:00'}}
  const reopened = dailyRows(metadata,definitions,'raid')
  reopened[0]!.enabled=true
  expect(rows[0]?.enabled).toBe(false)
 })
})


it('日服按游戏执行顺序整理日课，保留未勾选项的设置和实际消耗开关', () => {
  const { rows, defaults } = jpDailyRows({ label: '日课', desc: '', params: [
    { key: 'steps', type: 'checks', options: ['收远征', '锻刀', '演练'], default: ['收远征', '演练'] },
    { key: 'sakura_before_dispatch', type: 'toggle', default: false },
    { key: 'recipe_steel', type: 'number', default: 50 },
    { key: 'forge_speedup', type: 'toggle', default: false },
    { key: 'practice_team', type: 'select', default: '2' },
  ] }, { steps: ['演练', '收远征'], recipe_steel: 700, practice_team: '5' })
  expect(defaults).toEqual(['收远征', '演练'])
  expect(rows[1].enabled).toBe(false)
  expect(rows[1].nodes[0].params.recipe_steel).toBe(700)
  rows[0].nodes[0].params.sakura_before_dispatch = true
  expect(jpDailyParams(rows)).toEqual({ steps: ['收远征', '演练'], sakura_before_dispatch: true,
    recipe_steel: 700, forge_speedup: false, practice_team: '5' })
})
