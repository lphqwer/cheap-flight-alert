-- 初始資料：settings、出發地、目的地（docs/planning/requirements.md「初始城市清單」）。
-- invite_code_hash 先為 NULL（未設定時不接受訂閱），由 scripts/set_invite_code.py 寫入。

INSERT INTO settings (id, default_threshold_pct, threshold_min_pct, threshold_max_pct, subscriber_limit, invite_code_hash, updated_at)
VALUES (1, 20, 10, 60, 50, NULL, strftime('%Y-%m-%dT%H:%M:%SZ', 'now'));

INSERT INTO origins (id, name_zh, airport_codes, sort_order) VALUES
  ('taipei', '台北', 'TPE,TSA', 1),
  ('taichung', '台中', 'RMQ', 2),
  ('kaohsiung', '高雄', 'KHH', 3);

INSERT INTO destinations (country_code, country_name_zh, country_sort, city_code, city_name_zh, airport_codes, sort_order) VALUES
  ('JP', '日本', 1, 'TYO', '東京', 'NRT,HND', 1),
  ('JP', '日本', 1, 'OSA', '大阪', 'KIX', 2),
  ('JP', '日本', 1, 'NGO', '名古屋', 'NGO', 3),
  ('JP', '日本', 1, 'FUK', '福岡', 'FUK', 4),
  ('JP', '日本', 1, 'SPK', '札幌', 'CTS', 5),
  ('JP', '日本', 1, 'OKA', '沖繩', 'OKA', 6),
  ('KR', '韓國', 2, 'SEL', '首爾', 'ICN,GMP', 1),
  ('KR', '韓國', 2, 'PUS', '釜山', 'PUS', 2),
  ('KR', '韓國', 2, 'CJU', '濟州', 'CJU', 3),
  ('CN', '中國', 3, 'SHA', '上海', 'PVG,SHA', 1),
  ('CN', '中國', 3, 'BJS', '北京', 'PEK,PKX', 2),
  ('CN', '中國', 3, 'XMN', '廈門', 'XMN', 3),
  ('CN', '中國', 3, 'CAN', '廣州', 'CAN', 4),
  ('CN', '中國', 3, 'SZX', '深圳', 'SZX', 5),
  ('CN', '中國', 3, 'CTU', '成都', 'TFU,CTU', 6),
  ('HK', '香港', 4, 'HKG', '香港', 'HKG', 1),
  ('MO', '澳門', 5, 'MFM', '澳門', 'MFM', 1),
  ('SG', '新加坡', 6, 'SIN', '新加坡', 'SIN', 1),
  ('TH', '泰國', 7, 'BKK', '曼谷', 'BKK,DMK', 1),
  ('TH', '泰國', 7, 'CNX', '清邁', 'CNX', 2),
  ('TH', '泰國', 7, 'HKT', '普吉島', 'HKT', 3),
  ('VN', '越南', 8, 'HAN', '河內', 'HAN', 1),
  ('VN', '越南', 8, 'SGN', '胡志明市', 'SGN', 2),
  ('VN', '越南', 8, 'DAD', '峴港', 'DAD', 3),
  ('PH', '菲律賓', 9, 'MNL', '馬尼拉', 'MNL', 1),
  ('PH', '菲律賓', 9, 'CEB', '宿霧', 'CEB', 2),
  ('PH', '菲律賓', 9, 'MPH', '長灘島', 'MPH,KLO', 3),
  ('MY', '馬來西亞', 10, 'KUL', '吉隆坡', 'KUL', 1),
  ('MY', '馬來西亞', 10, 'PEN', '檳城', 'PEN', 2),
  ('MY', '馬來西亞', 10, 'BKI', '亞庇', 'BKI', 3),
  ('ID', '印尼', 11, 'DPS', '峇里島', 'DPS', 1),
  ('ID', '印尼', 11, 'JKT', '雅加達', 'CGK', 2),
  ('US', '美國', 12, 'LAX', '洛杉磯', 'LAX', 1),
  ('US', '美國', 12, 'SFO', '舊金山', 'SFO', 2),
  ('US', '美國', 12, 'SEA', '西雅圖', 'SEA', 3),
  ('US', '美國', 12, 'NYC', '紐約', 'JFK,EWR', 4),
  ('AU', '澳洲', 13, 'SYD', '雪梨', 'SYD', 1),
  ('AU', '澳洲', 13, 'MEL', '墨爾本', 'MEL', 2),
  ('AU', '澳洲', 13, 'BNE', '布里斯本', 'BNE', 3),
  ('EU', '歐洲', 14, 'LON', '倫敦', 'LHR,LGW', 1),
  ('EU', '歐洲', 14, 'PAR', '巴黎', 'CDG', 2),
  ('EU', '歐洲', 14, 'AMS', '阿姆斯特丹', 'AMS', 3),
  ('EU', '歐洲', 14, 'FRA', '法蘭克福', 'FRA', 4),
  ('EU', '歐洲', 14, 'MUC', '慕尼黑', 'MUC', 5),
  ('EU', '歐洲', 14, 'VIE', '維也納', 'VIE', 6),
  ('EU', '歐洲', 14, 'PRG', '布拉格', 'PRG', 7),
  ('EU', '歐洲', 14, 'ROM', '羅馬', 'FCO', 8);
