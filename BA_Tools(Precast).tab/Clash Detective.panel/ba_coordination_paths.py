# -*- coding: utf-8 -*-
"""Shared BA Tools coordination report and baseline destinations."""
import os
import re
import time
import uuid
from pyrevit.api import DB
from System.IO import File, Directory
from System.Text import UTF8Encoding

ROOT = u'D:\\BIM Coordination'

def safe_name(value):
    s = re.sub(u'[<>:"/\\\\|?*\\x00-\\x1f]', '_', value or '').strip(' .')
    if not s:
        raise ValueError('A project name is required for BIM Coordination.')
    if re.match(r'^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\.|$)',s,re.I):
        s = '_' + s
    return s

def identify(doc):
    title = safe_name(re.sub(r'(?i)\.rvt$', '', doc.Title))
    for name in ('Villa Type','VILLA TYPE','Villa_Type'):
        p = doc.ProjectInformation.LookupParameter(name)
        if p and p.StorageType == DB.StorageType.String and (p.AsString() or '').strip():
            return title, safe_name(p.AsString())
    prefixes = set()
    for a in DB.FilteredElementCollector(doc).OfClass(DB.AssemblyInstance):
        code = a.Name.split('-')[0].strip().upper()
        if re.match(r'^[A-Z]{1,4}\d+[A-Z]{1,5}$',code):
            prefixes.add(code)
    if len(prefixes)==1:
        return title, prefixes.pop()
    match = re.search(r'(?i)(?:^|[-_ ])(\d+[BM]R[-_][A-Z]{3}[-_][A-Z]{3})(?:[-_ ]|$)',title)
    return title, match.group(1) if match else title

def folder(project,group=None):
    root = os.path.join(ROOT,project[0])
    path = os.path.join(root,group) if group else root
    try:
        Directory.CreateDirectory(path)
    except Exception as exc:
        raise IOError(u'Cannot access {}. Check the D drive and folder permissions. {}'.format(path,exc))
    return path

def output(project,label,ext):
    dest = folder(project,'Baselines' if ext=='json' else 'Exports')
    stem = u'{}-{}-{}'.format(project[1],label,time.strftime('%Y-%m-%d'))
    i = 1
    while True:
        suffix = '' if i==1 else '-{:02d}'.format(i)
        path = os.path.join(dest,stem+suffix+'.'+ext)
        if len(path)>215:
            raise ValueError('The coordination output path is too long. Shorten the model or villa name.')
        if not os.path.exists(path):
            return path
        i += 1

def write_new(path,text,bom=True):
    tmp = path+'.'+uuid.uuid4().hex+'.tmp'
    try:
        File.WriteAllText(tmp,text,UTF8Encoding(bom))
        File.Move(tmp,path)
    finally:
        if File.Exists(tmp):File.Delete(tmp)

