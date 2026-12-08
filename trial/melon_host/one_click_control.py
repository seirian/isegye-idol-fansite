"""Private single-session control. Never claims a scheduled or hosting PHP run."""
import operator_import as oi


def wrap(original,slot):
    a='`seirian`.`isegye_melon_trial_attempt`';c='`seirian`.`isegye_melon_trial_capture`'
    marker=f"SELECT {slot} AS slot_utc, IF(prev=0,'saved','already_saved') AS result"
    if original.count(marker)!=1: raise ValueError('Unexpected import report')
    def track(name):return original.replace(marker, 'SET @'+name+'=IF(prev=0,1,2);\n '+marker)
    fp=f"(SELECT UNHEX(SHA2(GROUP_CONCAT(CONCAT_WS('|',a.chart,a.started_utc,c.stored_utc,c.source_sha,c.ranks_sha) ORDER BY a.chart SEPARATOR ';'),256)) FROM {a} a JOIN {c} c USING(slot_utc,chart) WHERE a.slot_utc={slot})"
    return ("-- Private one-slot trial: execute the same reviewed transaction twice, without a scheduler or DDL.\nSET @m_first=NULL,@m_again=NULL,@m_before=NULL;\n"+track('m_first')+f'\nSET @m_before={fp};\n'+track('m_again')+f"\nSELECT {slot} AS slot_utc, IF(@m_first=1,'saved','already_saved') AS first_import, IF(@m_again=2,'already_saved','unexpected') AS second_import, IF(@m_first IN (1,2) AND @m_again=2 AND @m_before IS NOT NULL AND @m_before={fp},'PASS','FAIL') AS idempotent_readback;\n")


def package(slot,charts):return wrap(oi.render(slot,charts),slot)
