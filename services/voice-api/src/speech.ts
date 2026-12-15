const small=['ноль','один','два','три','четыре','пять','шесть','семь','восемь','девять','десять','одиннадцать','двенадцать','тринадцать','четырнадцать','пятнадцать','шестнадцать','семнадцать','восемнадцать','девятнадцать'];
const tens=['','','двадцать','тридцать','сорок','пятьдесят'];
const genitive=['нуля','одного','двух','трёх','четырёх','пяти','шести','семи','восьми','девяти','десяти','одиннадцати','двенадцати','тринадцати','четырнадцати','пятнадцати','шестнадцати','семнадцати','восемнадцати','девятнадцати'];
const dative=['нулю','одному','двум','трём','четырём',...genitive.slice(5)];
const obliqueTens=['','','двадцати','тридцати','сорока','пятидесяти'];
type TimeCase='nominative'|'accusative'|'genitive'|'dative';
function words(n:number,female=false,form:TimeCase='nominative'):string {
  const numbers=form==='genitive'?genitive:form==='dative'?dative:small;
  const decades=form==='genitive'||form==='dative'?obliqueTens:tens;
  const last=n%10;
  if(female&&last===1&&n!==11){
    const one=form==='genitive'||form==='dative'?'одной':form==='accusative'?'одну':'одна';
    return n<10?one:`${decades[Math.floor(n/10)]} ${one}`;
  }
  if(female&&last===2&&n!==12&&(form==='nominative'||form==='accusative'))return n<10?'две':`${decades[Math.floor(n/10)]} две`;
  return n<20?numbers[n]:[decades[Math.floor(n/10)],last?numbers[last]:''].filter(Boolean).join(' ');
}
function unit(n:number,one:string,few:string,many:string){return n%100>=11&&n%100<=14?many:n%10===1?one:n%10>=2&&n%10<=4?few:many;}
function timeUnit(n:number,minute:boolean,form:TimeCase){
  const singular=n%10===1&&n%100!==11;
  if(form==='genitive')return minute?(singular?'минуты':'минут'):(singular?'часа':'часов');
  if(form==='dative')return minute?(singular?'минуте':'минутам'):(singular?'часу':'часам');
  return minute?unit(n,form==='accusative'?'минуту':'минута','минуты','минут'):unit(n,'час','часа','часов');
}
export function speechText(text:string):string {
  return text.replace(/(?:(?<![\p{L}])(с|со|до|после|около|к|ко|в)\s+)?\b([01]?\d|2[0-3]):([0-5]\d)\b/giu,(raw,preposition:string|undefined,h:string,m:string,index:number)=>{
    if(!preposition){
      const before=text.slice(0,index).split(/[.!?;\n,]/u).at(-1)?.match(/\p{L}+(?=[^\p{L}]*$)/u)?.[0];
      const after=text.slice(index+raw.length).split(/[.!?;\n,]/u)[0].match(/\p{L}+/u)?.[0];
      const word=before??after;
      if(!word||!/[а-яё]/iu.test(word))return raw;
    }
    const hour=Number(h),minute=Number(m);
    const p=preposition?.toLowerCase();
    const form:TimeCase=p==='к'||p==='ко'?'dative':p==='в'?'accusative':p?'genitive':'nominative';
    return (preposition?preposition+' ':'')+`${words(hour,false,form)} ${timeUnit(hour,false,form)}`+
      (minute?` ${words(minute,true,form)} ${timeUnit(minute,true,form)}`:'');
  });
}
