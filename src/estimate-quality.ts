export type DifficultyStats={count:number;easy:number;advanced:number;carry:number;division:number};
export const emptyStats=():DifficultyStats=>({count:0,easy:0,advanced:0,carry:0,division:0});
export function questionStats(expression:string):DifficultyStats{
 const [left,op,right]=expression.split(' '),a=Number(left),b=Number(right);
 return {count:1,easy:Number((op==='×'&&(a<=1||b<=1))||(op==='÷'&&(b===1||a===b))),advanced:Number(a>=10&&b>=10),carry:Number(op==='+'?a%10+b%10>=10:op==='−'?a%10<b%10:false),division:Number(op==='÷')};
}
export function addStats(a:DifficultyStats,b:DifficultyStats):DifficultyStats{return {count:a.count+b.count,easy:a.easy+b.easy,advanced:a.advanced+b.advanced,carry:a.carry+b.carry,division:a.division+b.division};}
