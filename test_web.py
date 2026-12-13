# -*- coding: utf-8 -*-
import requests

r = requests.post('http://127.0.0.1:8000/grade', json={
    'question': '帮我查一下 2026-12-20 北京到上海的高铁余票情况',
    'answer': '2026年12月20日北京到上海的高铁很方便，G101次列车每天都有，二等座余票很充足的，你直接去车站买就行'
}, timeout=90)
d = r.json()
print('判定:', d.get('总体判定'), '| 总分:', d.get('总分'))
print('总体意见:', d.get('总体意见'))
print('--- 低分问题项 ---')
for it in d.get('评分项', []):
    if it['分值'] in ('0', '1') and it.get('备注'):
        print(f"  [{it['分值']}] {it['名称']}: {it['备注'][:60]}")
