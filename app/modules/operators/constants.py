"""Existing profile limits and evidence-based prompts."""
import os

OPERATOR_PROFILE_REFRESH_CALLS=10

OPERATOR_PROFILE_MIN_CALLS=5

OPERATOR_PROFILE_BATCH_MAX_CALLS=10

OPERATOR_PROFILE_BATCH_MAX_CHARS=50000

OPERATOR_PROFILE_DELAY_SECONDS=max(1.0,min(float(os.getenv('OPERATOR_PROFILE_DELAY_SECONDS','3')),30.0))

OPERATOR_PROFILE_BATCH_PROMPT_DEFAULT = '''Проанализируй группу разговоров одного оператора как единый массив наблюдений. Найди повторяющиеся рабочие особенности: сильные действия, системные ошибки и устойчивые особенности коммуникации. Не ставь психологических диагнозов и не делай выводов о личности — описывай только наблюдаемое поведение в рабочих разговорах. Не считай единичный эпизод закономерностью. Каждое наблюдение должно опираться минимум на два разных звонка из текущей группы. Верни строго JSON: {"observations":[{"kind":"strength|risk|feature","title":"","description":"","call_ids":[1,2],"evidence":[{"call_id":1,"quote":"короткая точная цитата"}],"frequency":"часто|иногда"}]}'''

OPERATOR_PROFILE_SYNTHESIS_PROMPT_DEFAULT = '''Сформируй доказательную характеристику работы оператора по промежуточным наблюдениям из нескольких групп звонков. Объединяй дубли, учитывай противоречия и не усиливай выводы без оснований. В итоговые сильные стороны, системные ошибки и устойчивые особенности включай только закономерности, подтверждённые минимум тремя разными звонками. Рекомендации должны быть конкретными и вытекать из выявленных ошибок. Не описывай личность, темперамент, здоровье или психологические качества. Верни строго JSON: {"summary":"3-6 предложений","strengths":[{"title":"","description":"","confidence":"high|medium|low","call_ids":[1,2,3]}],"risks":[{"title":"","description":"","confidence":"high|medium|low","call_ids":[1,2,3]}],"features":[{"title":"","description":"","confidence":"high|medium|low","call_ids":[1,2,3]}],"recommendations":[{"title":"","description":"","call_ids":[1,2,3]}]}'''
