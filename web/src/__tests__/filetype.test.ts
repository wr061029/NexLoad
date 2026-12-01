import { describe, expect, it } from 'vitest'

import { FILE_TYPE_SRC, fileTypeOf, fileTypeSrc } from '../filetype'

describe('文件类型识别', () => {
  it('常见扩展名落到对应类型', () => {
    expect(fileTypeOf('a.png')).toBe('image')
    expect(fileTypeOf('a.JPG')).toBe('image')          // 大小写不敏感
    expect(fileTypeOf('movie.mkv')).toBe('video')
    expect(fileTypeOf('song.flac')).toBe('audio')
    expect(fileTypeOf('材料.pdf')).toBe('pdf')
    expect(fileTypeOf('main.py')).toBe('code')
    expect(fileTypeOf('backup.7z')).toBe('archive')
    expect(fileTypeOf('读书笔记.md')).toBe('doc')
    expect(fileTypeOf('package.json')).toBe('code')
  })

  it('双扩展名按组合认，而不是只看最后一段', () => {
    expect(fileTypeOf('源码.tar.gz')).toBe('archive')
    expect(fileTypeOf('源码.tar.bz2')).toBe('archive')
    expect(fileTypeOf('源码.tar.xz')).toBe('archive')
    // 单看 .gz 也是 archive，但组合要显式命中
    expect(fileTypeOf('源码.gz')).toBe('archive')
  })

  it('目录一律是 folder', () => {
    expect(fileTypeOf('movies', true)).toBe('folder')
    expect(fileTypeOf('a.png', true)).toBe('folder')
  })

  it('没有扩展名 / 未知扩展名 → folder 兜底（用户指定）', () => {
    expect(fileTypeOf('README')).toBe('folder')
    expect(fileTypeOf('.gitkeep')).toBe('folder')
    expect(fileTypeOf('')).toBe('folder')
    expect(fileTypeOf('weird.zzz')).toBe('folder')
  })

  it('每个类型都有对应的图片地址', () => {
    for (const kind of Object.keys(FILE_TYPE_SRC)) {
      expect(FILE_TYPE_SRC[kind as keyof typeof FILE_TYPE_SRC]).toBeTruthy()
    }
    expect(fileTypeSrc('a.mp4')).toContain('video')
    expect(fileTypeSrc('nofile')).toContain('folder')
  })
})