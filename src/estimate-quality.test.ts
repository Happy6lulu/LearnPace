import {it,expect} from 'vitest';
import {questionStats,addStats,emptyStats} from './estimate-quality';
it('records observed question properties',()=>{
 const stats=addStats(emptyStats(),questionStats('17 + 8'));
 expect(stats.count).toBe(1);expect(stats.carry).toBe(1);
});
