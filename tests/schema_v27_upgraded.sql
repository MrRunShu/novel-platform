CREATE TABLE author_marks (
	ref TEXT NOT NULL, 
	marks JSON NOT NULL, 
	PRIMARY KEY (ref)
);
CREATE TABLE beats (
	id TEXT NOT NULL, 
	volume_id TEXT NOT NULL, 
	card_id TEXT, 
	position INTEGER NOT NULL, 
	who TEXT DEFAULT '' NOT NULL, 
	place TEXT DEFAULT '' NOT NULL, 
	line_id TEXT, 
	goal TEXT DEFAULT '' NOT NULL, 
	"conflict" TEXT DEFAULT '' NOT NULL, 
	outcome TEXT DEFAULT '' NOT NULL, 
	plant TEXT DEFAULT '' NOT NULL, 
	why TEXT DEFAULT '' NOT NULL, 
	change TEXT DEFAULT '' NOT NULL, 
	note TEXT DEFAULT '' NOT NULL, 
	close_seed_id TEXT, 
	state TEXT DEFAULT '' NOT NULL, 
	created TEXT NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(volume_id) REFERENCES volumes (id) ON DELETE CASCADE, 
	FOREIGN KEY(card_id) REFERENCES cards (id) ON DELETE SET NULL, 
	FOREIGN KEY(line_id) REFERENCES lines (id) ON DELETE SET NULL, 
	FOREIGN KEY(close_seed_id) REFERENCES seeds (id) ON DELETE SET NULL
);
CREATE TABLE books (
	id TEXT NOT NULL, 
	title TEXT NOT NULL, 
	created TEXT NOT NULL, 
	world_done JSON NOT NULL, 
	last_position JSON, last_opened TEXT, "abilities" JSON, "line_serial" INTEGER NOT NULL DEFAULT 0, abilities_proposal JSON, "genres" JSON NOT NULL DEFAULT '[]', pitch_step TEXT NOT NULL DEFAULT '', "review_on" BOOLEAN NOT NULL DEFAULT 1, 
	PRIMARY KEY (id)
);
CREATE TABLE cards (
	id TEXT NOT NULL, 
	volume_id TEXT NOT NULL, 
	position INTEGER NOT NULL, 
	slot TEXT NOT NULL, 
	status TEXT NOT NULL, 
	source TEXT NOT NULL, 
	created TEXT NOT NULL, 
	body TEXT NOT NULL, 
	updated_at TEXT NOT NULL, "endpoint" TEXT NOT NULL DEFAULT '', "pending" TEXT NOT NULL DEFAULT '', "entered" BOOLEAN NOT NULL DEFAULT 0, "snapshot" JSON, "ai_touched" BOOLEAN NOT NULL DEFAULT 0, "planned_resources" JSON NOT NULL DEFAULT '[]', "idea" TEXT NOT NULL DEFAULT '', "people" JSON NOT NULL DEFAULT '[]', "attached_lines" JSON NOT NULL DEFAULT '[]', "questions" JSON NOT NULL DEFAULT '[]', "touched" JSON NOT NULL DEFAULT '[]', "candidate_lines" JSON NOT NULL DEFAULT '[]', "directions" JSON, planned_at TEXT NOT NULL DEFAULT '', "rejected_lines" JSON NOT NULL DEFAULT '[]', "planned_inputs" TEXT NOT NULL DEFAULT '', "released_beats" JSON NOT NULL DEFAULT '[]', "was_merged" BOOLEAN NOT NULL DEFAULT 0, 
	PRIMARY KEY (id), 
	FOREIGN KEY(volume_id) REFERENCES volumes (id) ON DELETE CASCADE
);
CREATE TABLE chapters (
	id TEXT NOT NULL, 
	card_id TEXT NOT NULL, 
	position INTEGER NOT NULL, 
	status TEXT NOT NULL, 
	source TEXT NOT NULL, 
	created TEXT NOT NULL, "task" TEXT NOT NULL DEFAULT '', "end_state" TEXT NOT NULL DEFAULT '', "needs" JSON NOT NULL DEFAULT '[]', "withheld" JSON NOT NULL DEFAULT '[]', "summary" TEXT NOT NULL DEFAULT '', "check" JSON, "bundle" JSON, "ai_touched" BOOLEAN NOT NULL DEFAULT 0, "unit_id" TEXT REFERENCES units(id) ON DELETE SET NULL, "lines" JSON NOT NULL DEFAULT '[]', "update_error" TEXT NOT NULL DEFAULT '', "switches" JSON NOT NULL DEFAULT '[]', "tension" INTEGER NOT NULL DEFAULT 0, 
	PRIMARY KEY (id), 
	FOREIGN KEY(card_id) REFERENCES cards (id) ON DELETE CASCADE
);
CREATE TABLE chat_sessions (
	id TEXT NOT NULL, 
	title TEXT NOT NULL, 
	deduce BOOLEAN NOT NULL, 
	started_on TEXT NOT NULL, 
	created TEXT NOT NULL, 
	last_used TEXT NOT NULL, 
	PRIMARY KEY (id)
);
CREATE TABLE docs (
	id TEXT NOT NULL, 
	name TEXT NOT NULL, 
	category TEXT NOT NULL, 
	content TEXT NOT NULL, 
	created TEXT NOT NULL, 
	updated_at TEXT NOT NULL, 
	PRIMARY KEY (id)
);
CREATE TABLE factions (
	id TEXT NOT NULL, 
	position INTEGER NOT NULL, 
	name TEXT NOT NULL, 
	intro TEXT NOT NULL, 
	created TEXT NOT NULL, 
	updated_at TEXT NOT NULL, 
	PRIMARY KEY (id)
);
CREATE TABLE facts (
	id TEXT NOT NULL, 
	text TEXT NOT NULL, 
	created TEXT NOT NULL, 
	PRIMARY KEY (id)
);
CREATE TABLE knowings (
	id TEXT NOT NULL, 
	fact_id TEXT NOT NULL, 
	who TEXT NOT NULL, 
	chapter_id TEXT NOT NULL, 
	done BOOLEAN DEFAULT '0' NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (fact_id, who), 
	FOREIGN KEY(fact_id) REFERENCES facts (id) ON DELETE CASCADE, 
	FOREIGN KEY(chapter_id) REFERENCES chapters (id) ON DELETE CASCADE
);
CREATE TABLE line_entries (
	record_id TEXT NOT NULL, 
	line_id TEXT NOT NULL, 
	relation TEXT DEFAULT '' NOT NULL, 
	closes_seed_id TEXT, 
	closes_line BOOLEAN DEFAULT '0' NOT NULL, 
	PRIMARY KEY (record_id, line_id), 
	FOREIGN KEY(record_id) REFERENCES line_records (id) ON DELETE CASCADE, 
	FOREIGN KEY(line_id) REFERENCES lines (id) ON DELETE CASCADE, 
	FOREIGN KEY(closes_seed_id) REFERENCES seeds (id) ON DELETE SET NULL
);
CREATE TABLE line_records (
	id TEXT NOT NULL, 
	card_id TEXT, 
	chapter_id TEXT, 
	text TEXT NOT NULL, 
	note TEXT NOT NULL, 
	start INTEGER, 
	"end" INTEGER, 
	state TEXT DEFAULT '' NOT NULL, 
	created TEXT NOT NULL, 
	vol_no INTEGER DEFAULT '0' NOT NULL, 
	card_no INTEGER DEFAULT '0' NOT NULL, 
	chap_no INTEGER DEFAULT '0' NOT NULL, 
	card_name TEXT DEFAULT '' NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(card_id) REFERENCES cards (id) ON DELETE SET NULL, 
	FOREIGN KEY(chapter_id) REFERENCES chapters (id) ON DELETE SET NULL
);
CREATE TABLE lines (
	id TEXT NOT NULL, 
	name TEXT NOT NULL, 
	role TEXT NOT NULL, 
	serial INTEGER NOT NULL, 
	state TEXT DEFAULT '' NOT NULL, 
	opened_by_record TEXT, 
	created TEXT NOT NULL, 
	is_main BOOLEAN DEFAULT '0' NOT NULL, 
	is_long BOOLEAN DEFAULT '0' NOT NULL, 
	is_reference BOOLEAN DEFAULT '0' NOT NULL, 
	main_impact TEXT DEFAULT '' NOT NULL, 
	planned_clash TEXT DEFAULT '' NOT NULL, 
	people_note TEXT DEFAULT '' NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (name), 
	FOREIGN KEY(opened_by_record) REFERENCES line_records (id) ON DELETE SET NULL
);
CREATE TABLE people (
	id TEXT NOT NULL, 
	faction_id TEXT NOT NULL, 
	position INTEGER NOT NULL, 
	name TEXT NOT NULL, 
	tags JSON NOT NULL, 
	body TEXT NOT NULL, 
	created TEXT NOT NULL, 
	updated_at TEXT NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(faction_id) REFERENCES factions (id) ON DELETE CASCADE
);
CREATE TABLE person_states (
	id TEXT NOT NULL, 
	person_id TEXT NOT NULL, 
	item TEXT NOT NULL, 
	value TEXT NOT NULL, 
	ref JSON, 
	chapter_id TEXT, 
	label TEXT NOT NULL, 
	seq INTEGER NOT NULL, 
	state TEXT DEFAULT '' NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(person_id) REFERENCES people (id) ON DELETE CASCADE, 
	FOREIGN KEY(chapter_id) REFERENCES chapters (id) ON DELETE SET NULL
);
CREATE TABLE resource_changes (
	id TEXT NOT NULL, 
	resource_id TEXT NOT NULL, 
	kind TEXT NOT NULL, 
	result TEXT NOT NULL, 
	card_id TEXT, 
	chapter_id TEXT, 
	delta FLOAT, 
	label TEXT NOT NULL, 
	note TEXT NOT NULL, 
	state TEXT DEFAULT '' NOT NULL, 
	created TEXT NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(resource_id) REFERENCES resources (id) ON DELETE CASCADE, 
	FOREIGN KEY(card_id) REFERENCES cards (id) ON DELETE SET NULL, 
	FOREIGN KEY(chapter_id) REFERENCES chapters (id) ON DELETE SET NULL
);
CREATE TABLE resources (
	id TEXT NOT NULL, 
	person_id TEXT NOT NULL, 
	name TEXT NOT NULL, 
	note TEXT NOT NULL, 
	state TEXT DEFAULT '' NOT NULL, 
	grade_ref JSON, 
	unit TEXT DEFAULT '' NOT NULL, 
	created TEXT NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (person_id, name), 
	FOREIGN KEY(person_id) REFERENCES people (id) ON DELETE CASCADE
);
CREATE TABLE schema_info (
	version INTEGER NOT NULL, 
	PRIMARY KEY (version)
);
CREATE TABLE seeds (
	id TEXT NOT NULL, 
	what TEXT NOT NULL, 
	plan_close TEXT DEFAULT '' NOT NULL, 
	line_id TEXT, 
	chapter_id TEXT, 
	close_chapter_id TEXT, 
	record_id TEXT, 
	planted BOOLEAN DEFAULT '0' NOT NULL, 
	vol_no INTEGER DEFAULT '0' NOT NULL, 
	card_no INTEGER DEFAULT '0' NOT NULL, 
	chap_no INTEGER DEFAULT '0' NOT NULL, 
	card_name TEXT DEFAULT '' NOT NULL, 
	created TEXT NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(line_id) REFERENCES lines (id) ON DELETE SET NULL, 
	FOREIGN KEY(chapter_id) REFERENCES chapters (id) ON DELETE SET NULL, 
	FOREIGN KEY(close_chapter_id) REFERENCES chapters (id) ON DELETE SET NULL, 
	FOREIGN KEY(record_id) REFERENCES line_records (id) ON DELETE SET NULL
);
CREATE TABLE seen_chapters (
	card_id TEXT NOT NULL, 
	chapter_id TEXT NOT NULL, 
	PRIMARY KEY (card_id, chapter_id), 
	FOREIGN KEY(card_id) REFERENCES cards (id) ON DELETE CASCADE, 
	FOREIGN KEY(chapter_id) REFERENCES chapters (id) ON DELETE CASCADE
);
CREATE TABLE shifts (
	id TEXT NOT NULL, 
	card_id TEXT NOT NULL, 
	chapter_id TEXT, 
	position INTEGER NOT NULL, 
	kind TEXT NOT NULL, 
	content TEXT DEFAULT '' NOT NULL, 
	person_id TEXT, 
	"before" TEXT DEFAULT '' NOT NULL, 
	"after" TEXT DEFAULT '' NOT NULL, 
	tag TEXT DEFAULT '' NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(card_id) REFERENCES cards (id) ON DELETE CASCADE, 
	FOREIGN KEY(chapter_id) REFERENCES chapters (id) ON DELETE SET NULL, 
	FOREIGN KEY(person_id) REFERENCES people (id) ON DELETE SET NULL
);
CREATE TABLE turn_log (
	seq INTEGER NOT NULL, 
	turn_id TEXT NOT NULL, 
	session_id TEXT NOT NULL, 
	tbl TEXT NOT NULL, 
	op TEXT NOT NULL, 
	"key" TEXT NOT NULL, 
	old TEXT, 
	new TEXT, 
	PRIMARY KEY (seq)
);
CREATE TABLE units (
	id TEXT NOT NULL, 
	card_id TEXT NOT NULL, 
	position INTEGER NOT NULL, 
	name TEXT NOT NULL, 
	phase TEXT NOT NULL, 
	functions JSON NOT NULL, 
	secondary JSON NOT NULL, 
	lines JSON NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(card_id) REFERENCES cards (id) ON DELETE CASCADE
);
CREATE TABLE volumes (
	id TEXT NOT NULL, 
	position INTEGER NOT NULL, 
	name TEXT NOT NULL, 
	outline TEXT NOT NULL, 
	created TEXT NOT NULL, "idea" TEXT NOT NULL DEFAULT '', "tone" TEXT NOT NULL DEFAULT '', "line_ids" JSON NOT NULL DEFAULT '[]', "touched" JSON NOT NULL DEFAULT '[]', "outline_directions" JSON, "outline_proposal" JSON, "steps_done" JSON NOT NULL DEFAULT '[]', 
	PRIMARY KEY (id)
);
CREATE INDEX ix_beats_volume_position ON beats (volume_id, position);
CREATE INDEX ix_cards_volume_position ON cards (volume_id, position);
CREATE INDEX ix_chapters_card_position ON chapters (card_id, position);
CREATE INDEX ix_line_entries_line ON line_entries (line_id);
CREATE INDEX ix_people_faction_position ON people (faction_id, position);
CREATE INDEX ix_person_states_person ON person_states (person_id, seq);
CREATE INDEX ix_seen_chapters_chapter ON seen_chapters (chapter_id);
CREATE INDEX ix_shifts_card_position ON shifts (card_id, position);
CREATE INDEX ix_units_card_position ON units (card_id, position);
INSERT INTO schema_info (version) VALUES (27);
