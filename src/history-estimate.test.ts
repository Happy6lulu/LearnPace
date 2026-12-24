import {it,expect} from 'vitest';
import {arithmeticSignature,matchArithmeticTask} from './history-estimate';
it('parses and identifies arithmetic tasks without predicting a time',()=>{
 expect(matchArithmeticTask('100道20以内口算')).toMatchObject({count:100,max:20});
 expect(arithmeticSignature(100,20)).toContain(':20:100:');
});
