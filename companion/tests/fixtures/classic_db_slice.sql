-- A tiny MySQL dump in the shape of cmangos/classic-db, for tests of lorebook.ingest.gametext.
-- Every line of text here is invented for the tests; none of it is game text.

DROP TABLE IF EXISTS `quest_template`;
CREATE TABLE `quest_template` (
  `entry` mediumint(8) unsigned NOT NULL DEFAULT '0',
  `MinLevel` tinyint(3) unsigned NOT NULL DEFAULT '0',
  `Title` text,
  `Details` text,
  `OfferRewardText` text,
  `Objectives` text,
  `ObjectiveText1` text,
  `ObjectiveText2` text,
  `ObjectiveText3` text,
  `ObjectiveText4` text,
  `ReqCreatureOrGOId1` mediumint NOT NULL DEFAULT '0',
  `ReqCreatureOrGOId2` mediumint NOT NULL DEFAULT '0',
  `ReqCreatureOrGOId3` mediumint NOT NULL DEFAULT '0',
  `ReqCreatureOrGOId4` mediumint NOT NULL DEFAULT '0',
  PRIMARY KEY (`entry`)
) ENGINE=MyISAM DEFAULT CHARSET=utf8;
INSERT INTO `quest_template` VALUES (20,18,'Blackrock Menace','Bring me the axes, $N.','These axes were forged in the fires of Blackrock Spire, far beyond the Burning Steppes. Marshal Marris owes you, $N. Take this coin for your trouble.','Gather the stolen axes for the marshal.$B$BTalk to him in town.',NULL,NULL,NULL,NULL,0,0,0,0),(97279,1,'Wayward Weapons','The old watchtower above Lakeshire once guarded the road against the Gnolls of the hills.',NULL,'Drive off the raiders near the old camp.','Outrunner driven off',NULL,NULL,NULL,436,0,0,0),(900,30,'A Letter from Ashenvale','Long ago the priestesses of Elune sang in Blackfathom Deeps before the sea took it.','The Moon Guard never answered Thalindra\'s letters, and the tide came anyway.',NULL,NULL,NULL,NULL,NULL,0,0,0,0);

DROP TABLE IF EXISTS `page_text`;
CREATE TABLE `page_text` (
  `entry` mediumint(8) unsigned NOT NULL DEFAULT '0',
  `text` longtext NOT NULL,
  `next_page` mediumint(8) unsigned NOT NULL DEFAULT '0',
  PRIMARY KEY (`entry`)
) ENGINE=MyISAM DEFAULT CHARSET=utf8;
INSERT INTO `page_text` VALUES (1,'Lakeshire was raised by settlers from Stormwind who loved the quiet of the lake.$B$BThe chronicle goes on.',2),(2,'The Redridge Mountains were green and quiet until the Gnolls burned the old bridge.',0),(3,'Ashenvale whispers of Kaldorei dreams that no human of Stormwind can follow.',0);

DROP TABLE IF EXISTS `gameobject_template`;
CREATE TABLE `gameobject_template` (
  `entry` mediumint(8) unsigned NOT NULL DEFAULT '0',
  `type` tinyint(3) unsigned NOT NULL DEFAULT '0',
  `name` varchar(100) NOT NULL DEFAULT '',
  `data0` int(10) unsigned NOT NULL DEFAULT '0',
  PRIMARY KEY (`entry`)
) ENGINE=MyISAM DEFAULT CHARSET=utf8;
INSERT INTO `gameobject_template` VALUES (5000,9,'A Lakeshire Chronicle',1),(5001,3,'Supply Crate',2);

DROP TABLE IF EXISTS `item_template`;
CREATE TABLE `item_template` (
  `entry` mediumint(8) unsigned NOT NULL DEFAULT '0',
  `name` varchar(255) NOT NULL DEFAULT '',
  `PageText` mediumint(8) unsigned NOT NULL DEFAULT '0',
  PRIMARY KEY (`entry`)
) ENGINE=MyISAM DEFAULT CHARSET=utf8;
INSERT INTO `item_template` VALUES (7000,'Worn Note',3),(7001,'Plain Rock',0);

DROP TABLE IF EXISTS `creature_template`;
CREATE TABLE `creature_template` (
  `Entry` mediumint(8) unsigned NOT NULL DEFAULT '0',
  `Name` char(100) NOT NULL DEFAULT '',
  `GossipMenuId` mediumint(8) unsigned NOT NULL DEFAULT '0',
  PRIMARY KEY (`Entry`)
) ENGINE=MyISAM DEFAULT CHARSET=utf8;
INSERT INTO `creature_template` VALUES (382,'Marshal Marris',100),(436,'Blackrock Outrunner',101),(9999,'Nobody Known',100);

DROP TABLE IF EXISTS `gossip_menu`;
CREATE TABLE `gossip_menu` (
  `entry` smallint(6) unsigned NOT NULL DEFAULT '0',
  `text_id` mediumint(8) unsigned NOT NULL DEFAULT '0',
  PRIMARY KEY (`entry`,`text_id`)
) ENGINE=MyISAM DEFAULT CHARSET=utf8;
INSERT INTO `gossip_menu` VALUES (100,200),(101,201);

DROP TABLE IF EXISTS `npc_text`;
CREATE TABLE `npc_text` (
  `ID` mediumint(8) unsigned NOT NULL DEFAULT '0',
  `text0_0` longtext,
  `text0_1` longtext,
  PRIMARY KEY (`ID`)
) ENGINE=MyISAM DEFAULT CHARSET=utf8;
INSERT INTO `npc_text` VALUES (200,'The Blackrock orcs came down from the Burning Steppes the summer Marris\'s bridge fell.','I can train you in the skills of the sword, if you have the coin.');

DROP TABLE IF EXISTS `npc_text_broadcast_text`;
CREATE TABLE `npc_text_broadcast_text` (
  `Id` mediumint(8) unsigned NOT NULL,
  `BroadcastTextId0` int(11) NOT NULL DEFAULT '0',
  PRIMARY KEY (`Id`)
) ENGINE=MyISAM DEFAULT CHARSET=utf8;
INSERT INTO `npc_text_broadcast_text` VALUES (201,300);

DROP TABLE IF EXISTS `broadcast_text`;
CREATE TABLE `broadcast_text` (
  `Id` int(11) NOT NULL DEFAULT '0',
  `Text` longtext,
  `Text1` longtext,
  PRIMARY KEY (`Id`)
) ENGINE=MyISAM DEFAULT CHARSET=utf8;
INSERT INTO `broadcast_text` VALUES (300,'Our warchief swore that Lakeshire would burn before the Stormwind army came.',NULL);
