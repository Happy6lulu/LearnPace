import type { Operations } from './practice';

// Exact task identity includes generation rules and completion criterion.
// A new question generator/difficulty definition must use a new signature version.
export const arithmeticSignature = (count:number,max:number,operations:Operations='add-subtract') => `arithmetic-${operations==='add-subtract'?'v1':'v2'}:${operations}:${max}:${count}:complete-and-correct`;

function chineseNumber(text:string):number {
 if (/^\d+$/.test(text)) return Number(text);
 const digits:Record<string,number>={零:0,〇:0,一:1,二:2,两:2,三:3,四:4,五:5,六:6,七:7,八:8,九:9};
 let result=0,current=0;
 for(const c of text){if(c in digits)current=digits[c];else{const unit=({十:10,百:100,千:1000} as Record<string,number>)[c];if(!unit)return NaN;result+=(current||1)*unit;current=0;}}
 return result+current;
}

export function matchArithmeticTask(text:string):{count:number;max:number;operations?:Operations}|null {
 if(!/口算|加减法|加减混合|乘法|除法|乘除/.test(text)||/小数|分数|负数|连加|连减|进位|退位|只做|只练|限时|比赛|竞赛|不想|不要|不做|不是|取消|假设|比如|例如|原理|正确率|背诵|孩子|小学生|成年人|成人|给别人|换人|刚开始|初学|年级|不熟练/.test(text)||/加法|减法/.test(text.replace(/加减法/g,'')))return null;
 const n='[0-9零〇一二两三四五六七八九十百千]+';
 const countMatch=text.match(new RegExp(`(${n})\\s*(?:道|题)`));
 const maxMatch=text.match(new RegExp(`(${n})\\s*以?内`));
 if(!countMatch||!maxMatch)return null;
 const count=chineseNumber(countMatch[1]),max=chineseNumber(maxMatch[1]);
 const operations:Operations|undefined=/乘/.test(text)&&/除/.test(text)?'multiply-divide':/乘/.test(text)?'multiply':/除/.test(text)?'divide':undefined;
 return count>=1&&count<=1000&&max>=2&&max<=100?{count,max,...(operations?{operations}:{})}:null;
}
