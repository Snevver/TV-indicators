// Pre-registered variants (written before looking at any result). Base for most ablations = V3.
const V3 = { h1Mode: 'Must not be against', swingLen: 3 };
module.exports = {
  V0_default_as_built: {},
  V1_h1_not_against: { h1Mode: 'Must not be against' },
  V2_swing3: { swingLen: 3 },
  V3_h1_not_against_swing3: V3,
  V4_V3_plus_equal_levels: { ...V3, useEQ: 'On' },
  V5_V3_max_risk_6ATR: { ...V3, maxRiskATR: 6 },
  V6_V3_no_HTF: { ...V3, h1Mode: 'Ignore', m15Mode: 'Ignore' },
  V7_V3_no_score: { ...V3, minScore: 0 },
  V8_V3_req_VWAP: { ...V3, reqVWAP: 'On' },
  V9_V3_req_EMA: { ...V3, reqEMA: 'On' },
  V10_V3_req_VWAP_EMA: { ...V3, reqVWAP: 'On', reqEMA: 'On' },
  V11_V3_req_vol: { ...V3, reqVol: 'On' },
  V12_V3_req_FVG: { ...V3, reqFVG: 'On' },
  V13_V3_room_2R: { ...V3, minRoomR: 2 },
  V14_V3_no_15M: { ...V3, m15Mode: 'Ignore' },
  V15_V3_h1_must_agree_swing3_m15_ignore: { ...V3, h1Mode: 'Must agree', m15Mode: 'Ignore' },
  V16_sweep_alone: { reqBreak: 'Off', h1Mode: 'Ignore', m15Mode: 'Ignore', minScore: 0 },
  V17_structure_alone: { reqSweep: 'Off', h1Mode: 'Ignore', m15Mode: 'Ignore', minScore: 0, swingLen: 3 },
  V18_HTF_plus_structure: { reqSweep: 'Off', h1Mode: 'Must agree', m15Mode: 'Ignore', minScore: 0, swingLen: 3 },
  V19_HTF_plus_sweep: { reqBreak: 'Off', h1Mode: 'Must agree', m15Mode: 'Ignore', minScore: 0 },
  V20_sweep_plus_structure_only: { ...V3, h1Mode: 'Ignore', m15Mode: 'Ignore', minScore: 0 },
  V21_V3_no_session_filter: { ...V3, sessionFilter: 'Off' },
  V22_HTF_plus_VWAP_EMA_structure: { reqSweep: 'Off', h1Mode: 'Must agree', m15Mode: 'Ignore', minScore: 0, swingLen: 3, reqVWAP: 'On', reqEMA: 'On' },
  FINAL_shipped_defaults: {}, // added after selection: must reproduce V5 exactly
};
