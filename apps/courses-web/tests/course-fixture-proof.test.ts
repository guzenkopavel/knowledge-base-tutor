import assert from 'node:assert/strict'
import test from 'node:test'
import { checkCatalog, checkCourseView, checkEnrollment } from './course-fixture-proof.ts'

const catalog = {courses: [{course:'english-foundations',edition:'1',editionId:'ed1',title:'A1'},
  {course:'other',edition:'1',editionId:'ed2',title:'Other'}]}
const view = {course:'english-foundations',edition:'1',editionId:'ed1',lesson:'cafe',
  current:{activity:'cafe.order'},enrollmentId:'00000000-0000-0000-0000-000000000001'}
test('catalog requires unique course and edition and unambiguous UI card',()=>{
  assert.equal(checkCatalog(catalog).editionId,'ed1')
  for (const courses of [[],[...catalog.courses,catalog.courses[0]],
    [catalog.courses[0],{...catalog.courses[1],title:'A1'}],
    [{...catalog.courses[0],edition:'2'}]]) assert.throws(()=>checkCatalog({courses}))
})
test('both lesson paths require exact identity and current activity',()=>{
  checkCourseView(view,'ed1','cafe')
  checkCourseView({...view,lesson:'hotel',current:{activity:'hotel.towels'}},'ed1','hotel')
  for (const change of [{course:'other'},{edition:'2'},{editionId:'ed2'},
    {lesson:'hotel'},{current:null},{current:{activity:'cafe.water'}}])
    assert.throws(()=>checkCourseView({...view,...change},'ed1','cafe'))
  assert.throws(()=>checkCourseView(view,'ed1','hotel'))
})
test('enrollment response bound to requested id and origin',async()=>{
  const calls:string[]=[]
  const page = {url:()=> 'http://127.0.0.1:19750/app',request:{get:async(url:string)=>{
    calls.push(url); return {ok:()=>true,json:async()=>view}
  }}} as any
  await checkEnrollment(page,view.enrollmentId,'ed1','cafe')
  assert.equal(calls[0],'http://127.0.0.1:19750/v1/courses/enrollments/'+view.enrollmentId)
  await assert.rejects(checkEnrollment(page,'00000000-0000-0000-0000-000000000002','ed1','cafe'))
  await assert.rejects(checkEnrollment(page,'../x','ed1','cafe'))
  await assert.rejects(checkEnrollment(page,view.enrollmentId,'ed2','cafe'))
})
