import hashlib,psycopg
from services.common.register import register
from services.memory.register_contact import register_contact
with psycopg.connect('') as db:
 register(db,{'app_id':'ac02-compose','config_revision':1,'tenants':['studio'],'config':{'memory_mode':'standard'},'credential':{'sha256':hashlib.sha256(b'ac02-compose-token').hexdigest(),'principal':'backend','tenants':['studio'],'permissions':['session.open','model.proxy']}})
 register_contact(db,{'app_id':'ac02-compose','tenant':'studio','principal':'backend','user':'u','persona':'p','relation':'r','channel':'web','audience':'private','speakers':[{'role':'user','id':'u'},{'role':'persona','id':'p'}]})
