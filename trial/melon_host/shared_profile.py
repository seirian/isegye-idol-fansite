"""Build (never deploy) the two-table, explicit opt-in shared-schema profile."""
import argparse
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
MARKER = 'isegye:melon-one-slot:shared:v1'
NAMES = ('melon_trial_attempt', 'melon_trial_capture')


def single(text, old, new):
    if text.count(old) != 1:
        raise ValueError('Source contract changed; review shared profile before building')
    return text.replace(old, new)


def build(database, directory):
    # Site-specific identifiers live in privately generated files, not request parameters.
    if not re.fullmatch(r'[a-z][a-z0-9_]{0,63}', database) or database in {'mysql','sys','information_schema','performance_schema','test'}:
        raise ValueError('Expected an explicitly approved application schema')
    ddl = (HERE/'schema.sql').read_text(encoding='utf-8')
    ddl = '\n'.join(s for s in ddl.splitlines() if not s.startswith('--'))
    php = (HERE/'index.php').read_text(encoding='utf-8')
    for name in NAMES:
        if 'CREATE TABLE '+name+' (' not in ddl or name not in php:
            raise ValueError('Unexpected table contract')
        ddl = re.sub(r'\b'+name+r'\b', 'isegye_'+name, ddl)
        php = re.sub(r'\b'+name+r'\b', 'isegye_'+name, php)
    if ddl.count('ENGINE=InnoDB;') != 2:
        raise ValueError('Unexpected storage contract')
    ddl = ddl.replace('ENGINE=InnoDB;', f"ENGINE=InnoDB COMMENT='{MARKER}';")
    names = ', '.join("'isegye_"+n+"'" for n in NAMES)
    ddl = f"""-- Import from phpMyAdmin after selecting the approved existing database.
-- No USE, database creation, DROP, ALTER, REPLACE, GRANT or writes to existing rows.
-- DDL is not a multi-statement transaction. After any failure, inspect and stop.
DELIMITER $$
BEGIN NOT ATOMIC
 IF NOT (BINARY DATABASE() <=> BINARY '{database}') THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Wrong or unselected database; no changes';
 END IF;
 IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema=DATABASE()
            AND LOWER(table_name) IN ({names})) THEN
   SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Trial name already exists; refusing to adopt or modify';
 END IF;
{ddl}
 SELECT TABLE_SCHEMA AS db_name, TABLE_NAME AS created_table, ENGINE, TABLE_COMMENT
 FROM information_schema.tables WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME IN ({names})
 ORDER BY TABLE_NAME;
END$$
DELIMITER ;
"""
    php = single(php, "(bool)preg_match('/^[A-Za-z0-9_]*melon_trial$/D',$dbname)", "$dbname==='"+database+"'")
    check = f'''    // Only the explicitly installed trial tables may be used in the shared schema.
    check($db->query('SELECT DATABASE()')->fetchColumn()==='{database}','wrong_shared_db');
    $guard=$db->query("SELECT TABLE_NAME,ENGINE,TABLE_TYPE,TABLE_COMMENT FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME IN ({names})")->fetchAll(PDO::FETCH_ASSOC);
    check(count($guard)===2,'shared_tables_missing');
    foreach($guard as $t) check($t['ENGINE']==='InnoDB' && $t['TABLE_TYPE']==='BASE TABLE' && $t['TABLE_COMMENT']==='{MARKER}','shared_table_not_owned');
'''
    php = single(php, '    $out=[]; $good=true;', check+'    $out=[]; $good=true;')
    directory.mkdir(exist_ok=False, parents=True)
    (directory/'install.sql').write_text(ddl, encoding='utf-8')
    (directory/'index.php').write_text(php, encoding='utf-8')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('database'); p.add_argument('output', type=Path)
    args=p.parse_args(); build(args.database,args.output)
