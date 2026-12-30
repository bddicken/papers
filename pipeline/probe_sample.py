import sys, time
import pyarrow as pa, pyarrow.parquet as pq, pyarrow.compute as pc
from pyarrow import fs
s3 = fs.S3FileSystem(anonymous=True, region='us-east-1')
path = 'openalex/data/parquet/works/updated_date=2026-07-27/part_0000.parquet'
cols = ['id','doi','title','publication_date','publication_year','language','type',
 'authorships.list.element.author.display_name','authors_count',
 'primary_topic.id','primary_topic.subfield.id','primary_topic.field.id','primary_topic.domain.id','primary_topic.score',
 'topics.list.element.id','primary_location.source.display_name','primary_location.source.id',
 'is_paratext','is_retracted','is_xpac','referenced_works.list.element','cited_by_count','fwci']
t=time.time()
f = pq.ParquetFile(s3.open_input_file(path), pre_buffer=True)
print('open',time.time()-t, f.metadata.num_rows, f.metadata.num_row_groups)
t=time.time()
tb = f.read_row_group(0, columns=cols)
print('read rg0', time.time()-t, tb.num_rows, tb.nbytes/1e6,'MB')
print(tb.schema)
import collections
d = tb.slice(0,4).to_pylist()
for r in d: print(r)
print(collections.Counter(tb['type'].to_pylist()).most_common())
print('xpac', pc.sum(tb['is_xpac']), 'paratext', pc.sum(tb['is_paratext']))
print(collections.Counter(tb['publication_year'].to_pylist()).most_common(8))
pf = [ (r['field']['id'] if r and r.get('field') else None) for r in tb['primary_topic'].to_pylist()]
print(collections.Counter(pf).most_common(30))
