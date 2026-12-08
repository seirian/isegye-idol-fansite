"""One click in an operator's current DB session; never claims an unattended trial."""
import operator_import as oi


def package(slot,charts):
    original=oi.render(slot,charts);A='`seirian`.`isegye_melon_trial_attempt`';C='`seirian`.`isegye_melon_trial_capture`';v="IF(prev=0,'saved','already_saved')";old=f'SELECT {slot} AS slot_utc, {v} AS result'
    if original.count(old)!=1: raise ValueError('Changed report contract')
    def tracked(name):return original.replace(old,f'SET @{name}={v};\n SELECT {slot} AS slot_utc, @{name} AS result')
    first=tracked('isegye_control_first');replay=tracked('isegye_control_replay')
    fingerprint=f"(SELECT SHA2(GROUP_CONCAT(CONCAT_WS('|',a.chart,a.started_utc,c.stored_utc,c.source_sha,c.ranks_sha) ORDER BY a.chart SEPARATOR ';'),256) FROM {A} a JOIN {C} c ON c.chart=a.chart AND c.slot_utc=a.slot_utc WHERE a.slot_utc={slot})"
    checks=[]
    for k,(raw,ranks) in charts.items():
        checks.append(f"EXISTS(SELECT 1 FROM {C} WHERE slot_utc={slot} AND chart='{k}' AND SHA2(source_bytes,256)=source_sha AND source_sha='{oi.sha(raw)}' AND SHA2(ranks_bytes,256)=ranks_sha AND ranks_sha='{oi.sha(ranks)}' AND JSON_LENGTH(CONVERT(ranks_bytes USING utf8mb4))=100)")
    check=' AND\n '.join(checks+[f'(SELECT COUNT(*) FROM {A} WHERE slot_utc={slot})=2',f'(SELECT COUNT(*) FROM {C} WHERE slot_utc={slot})=2']);hour=oi.datetime.fromtimestamp(slot,oi.KST).strftime('%Y-%m-%d %H:%M KST')
    return f'-- Private one-slot user-authorized DB check: {hour}. Two identical payload transactions, no schedule or DDL.\nSET @isegye_control_first=NULL,@isegye_control_replay=NULL,@isegye_control_fingerprint=NULL;\n'+first+f'\nSET @isegye_control_fingerprint={fingerprint};\n'+replay+f"\nSELECT '{hour}' AS source_hour,@isegye_control_first AS first_import,@isegye_control_replay AS replay,IF(@isegye_control_first IN ('saved','already_saved') AND @isegye_control_replay='already_saved' AND @isegye_control_fingerprint={fingerprint} AND {check},'PASS','FAIL') AS idempotent_readback;\n"
