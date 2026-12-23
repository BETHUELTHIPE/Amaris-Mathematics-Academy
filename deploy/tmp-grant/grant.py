"""TEMPORARY: give the live backup login read-only access. Prints no rows, hosts or credentials."""
import json, os, urllib.error, urllib.request
LIVE = "epkcuseloinygkakxxdu"
CHECK = """select has_schema_privilege('amaris_backup_ro','auth','usage') as usage,
  count(*) filter (where has_table_privilege('amaris_backup_ro',c.oid,'select')) as readable, count(*) as total,
  count(*) filter (where c.relkind<>'S' and has_table_privilege('amaris_backup_ro',c.oid,'insert,update,delete')) as writable,
  (select rolbypassrls from pg_roles where rolname='amaris_backup_ro') as reads_past_row_rules
  from pg_class c join pg_namespace n on n.oid=c.relnamespace where n.nspname='auth' and c.relkind in ('r','p','S')"""
def query(sql):
    request = urllib.request.Request(f"https://api.supabase.com/v1/projects/{LIVE}/database/query", method="POST",
        data=json.dumps({"query": sql}).encode(), headers={"Authorization": "Bearer " + os.environ["SUPABASE_PRODUCTION_AUTH_MANAGEMENT_TOKEN"], "Content-Type": "application/json", "User-Agent": "curl/8"})
    try:
        return json.loads(urllib.request.urlopen(request, timeout=30).read() or "[]")
    except urllib.error.HTTPError as error:
        text = error.read().decode(errors="replace")
        raise SystemExit(f"BLOCKED: Supabase answered {error.code} {[w for w in ('permission denied', 'does not exist', 'admin option') if w in text.lower()]}")
print("LOOK before", query(CHECK)[0])
MEMBER = """select r.rolinherit, m.inherit_option, m.set_option, m.admin_option, pg_get_userbyid(m.roleid) as role, pg_get_userbyid(m.grantor) as grantor
  from pg_roles r left join pg_auth_members m on m.member=r.oid where r.rolname='amaris_backup_ro'"""
print("LOOK membership", query(MEMBER))
query("grant pg_read_all_data to amaris_backup_ro with inherit true")
print("LOOK membership", query(MEMBER))
print("LOOK after", query(CHECK)[0])
