.PHONY: all clean analyze

PYTHON    ?= .venv/bin/python
AUDIO_IN  ?= data/input/meeting.m4a
WAV        = data/input/meeting.wav
VAD        = data/intermediate/vad_chunks.json
ASR        = data/intermediate/asr.json
ASR_WORDS  = data/intermediate/asr_words.json
DIAR       = data/intermediate/diarization.json
ALIGNED    = data/intermediate/aligned.json
NAMED      = data/intermediate/named.json
MEETING    = data/intermediate/meeting.json
NUM_SPK   ?= 0

all: $(MEETING)

$(WAV): $(AUDIO_IN)
	$(PYTHON) scripts/preprocess_audio.py $< $@

$(VAD): $(WAV)
	$(PYTHON) scripts/run_vad.py $< $@

$(ASR): $(WAV) $(VAD) config/context.yaml
	$(PYTHON) scripts/run_qwen_asr.py $(WAV) $(VAD) config/context.yaml $@
	$(PYTHON) scripts/convert_s2tw.py $@ $@

$(ASR_WORDS): $(ASR)
	$(PYTHON) scripts/merge_words.py $(ASR) $@

$(DIAR): $(WAV)
	$(PYTHON) scripts/run_pyannote.py $< $@ --num-speakers $(NUM_SPK) --min-speakers 2 --max-speakers 10

$(ALIGNED): $(ASR_WORDS) $(DIAR)
	$(PYTHON) scripts/assign_speakers.py $(ASR_WORDS) $(DIAR) $@

$(NAMED): $(ALIGNED) config/speakers.yaml
	$(PYTHON) scripts/map_speakers.py $(ALIGNED) config/speakers.yaml $@

$(MEETING): $(NAMED)
	$(PYTHON) scripts/merge_turns.py $< $@

analyze: $(MEETING)
	@echo "請在 Claude Code 中呼叫 meeting-analysis skill"

clean:
	rm -rf data/intermediate/* data/output/*
