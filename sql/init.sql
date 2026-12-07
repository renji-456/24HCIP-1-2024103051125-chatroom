-- 项目一：Redis 聊天室 —— MySQL 建库建表脚本
-- 执行方式：mysql -u root -p < sql/init.sql
-- 或在 MySQL Workbench / Navicat 中直接运行本文件

CREATE DATABASE IF NOT EXISTS chatroom
  DEFAULT CHARACTER SET utf8mb4
  DEFAULT COLLATE utf8mb4_unicode_ci;

USE chatroom;

-- 账号表：昵称唯一性的最终裁决者
CREATE TABLE IF NOT EXISTS account (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '自增主键',
  nickname      VARCHAR(32)  NOT NULL COMMENT '昵称',
  created_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '创建时间',
  last_login    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '最近登录时间',
  status        TINYINT      NOT NULL DEFAULT 1 COMMENT '1=在线 0=离线',
  UNIQUE KEY uk_nickname (nickname)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='账号表';

-- 消息表：历史事实层，幂等键保证归档不重复
CREATE TABLE IF NOT EXISTS message (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '自增主键，历史分页游标',
  idempotent_key VARCHAR(64) NOT NULL COMMENT '幂等键，Redis 消息体与此处共用',
  nickname      VARCHAR(32)  NOT NULL COMMENT '发送者昵称（冗余，历史查询不关联账号表）',
  content       VARCHAR(500) NOT NULL COMMENT '消息内容',
  sent_at       DATETIME(3)  NOT NULL COMMENT '发送时间',
  UNIQUE KEY uk_idempotent (idempotent_key),
  KEY idx_sent_at (sent_at),
  KEY idx_nick_id (nickname, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='消息归档表';

-- 审计表：登录/登出流水
CREATE TABLE IF NOT EXISTS audit_log (
  id            BIGINT AUTO_INCREMENT PRIMARY KEY COMMENT '自增主键',
  nickname      VARCHAR(32)  NOT NULL COMMENT '昵称',
  action        VARCHAR(10)  NOT NULL COMMENT 'login / logout',
  ip            VARCHAR(64)  DEFAULT NULL COMMENT '来源 IP',
  created_at    DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '时间',
  KEY idx_nick_time (nickname, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='登录审计表';
