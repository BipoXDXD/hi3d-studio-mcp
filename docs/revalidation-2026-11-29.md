# Revalidação do código publicado — 29/11/2026

Uma verificação independente repetiu as suítes existentes e comparou o checkout e
o pacote instalado com a versão publicada. **89 testes unitários e 8 regressões
com Blender real passaram novamente.** Este registro acrescenta documentação;
não introduz código de produção, testes novos nem novas operações pagas.

## Versão e correções já publicadas

A versão conferida foi o commit
[`98898cd`](https://github.com/BipoXDXD/hi3d-studio-mcp/commit/98898cdbb8c01f9e0556f2f61712f54a0a0e41bf),
confirmado na branch `main` do GitHub na data da verificação.

| Publicação anterior | Alterações já implementadas |
|---|---|
| [`5cd89fe`](https://github.com/BipoXDXD/hi3d-studio-mcp/commit/5cd89febcec301db5cbd8c87140b9a35683c5c76) | Leitura remota de tarefas concluídas pelo Studio após erro 5xx do CLI, validação de tarefa e conta, recuperação OAuth explicitamente em cache, retexturização OAuth com cotação e proteção contra repetição de submissão, correções de escopo de objetos e testes correspondentes. |
| [`98898cd`](https://github.com/BipoXDXD/hi3d-studio-mcp/commit/98898cdbb8c01f9e0556f2f61712f54a0a0e41bf) | Seis correções locais: exportação BLEND selecionada, divisão loose com exportação e preservação de partes pequenas, divisão por material restrita ao alvo, respeito a `weld="never"`, importação BLEND com `clear=False` sem substituir a cena e atualização dos limites após reparo. Inclui as oito regressões de escopo com Blender. |

Os detalhes das operações anteriores permanecem na
[matriz das 60 ferramentas](validation-2026-11-29.md) e na
[validação ampliada de opções](validation-options-2026-11-29.md).
Essas correções e testes já estavam publicados; a revalidação não os apresenta
como alterações novas deste PR.

## Resultados da revalidação

Ambiente local registrado: macOS, Python 3.14 e Blender 5.3.0 já instalado.

| Verificação | Resultado observado | Alcance |
|---|---|---|
| Arquivos versionados | 41 de 41 idênticos aos blobs do commit conferido | Comparação do checkout antes desta atualização de documentação; não inclui arquivos não versionados. |
| Pacote efetivamente instalado | 21 módulos Python idênticos ao fonte; nenhum diferente ou ausente | Comparação entre o pacote do ambiente configurado e `src/hi3d_studio_mcp`; não é uma instalação limpa. |
| Testes unitários | 89 executados, `OK`, com warnings tratados como erros | Suíte offline existente; nenhuma geração paga. |
| Regressões locais | 8 executadas, `OK`, com Blender real | Diretório temporário e fixtures próprios; não usam a cena do usuário. |
| CI da versão publicada | `completed` / `success`, mesmo SHA | [Execução 46236989480](https://github.com/BipoXDXD/hi3d-studio-mcp/actions/runs/46236989480), Python 3.11, 3.12, 3.13 e 3.14. |
| Cena original | SHA-256 idêntico ao comprovante anterior de restauração | Confirma preservação do arquivo, sem publicar a cena ou seu caminho privado. |

O CI executa os testes unitários e os smoke tests do CLI (`--version` e catálogo
com 60 ferramentas). **As oito regressões com Blender são evidência local; não
são executadas pelo workflow de CI atual.** O CI vinculado acima pertence ao
commit de código revalidado, não ao commit posterior deste documento.

### Regressões com Blender real

Os oito casos existentes em
[`tests/integration_scope_regressions.py`](../tests/integration_scope_regressions.py)
passaram novamente:

- Exportação BLEND selecionada exclui o vizinho e preserva a cena ativa.
- Exportação BLEND completa mantém todos os objetos da cena.
- Falha na exportação selecionada limpa a cena temporária.
- Divisão loose preserva partes pequenas e exporta as peças.
- Divisão por material exclui malhas não relacionadas.
- Importação BLEND com append preserva objetos existentes.
- `weld="never"` preserva os vértices separados da fixture.
- Reparo fecha um buraco real e atualiza os limites da geometria.

### Reprodução

No checkout da versão indicada, usando um ambiente com as dependências e Blender
já disponíveis, execute a partir da raiz do repositório:

```bash
PYTHONPATH=src python3 -W error -m unittest discover -s tests -v
PYTHONPATH=src python3 -m unittest tests/integration_scope_regressions.py -v
```

O primeiro comando descobre a suíte unitária. O segundo executa explicitamente
as regressões de integração, que criam e limpam seu próprio diretório temporário.
Nenhum dos dois envia uma geração ao Hi3D. Não é necessário baixar novamente os
modelos privados usados nas operações de nuvem anteriores.

## Evidências, artefatos e limites

Este documento sintetiza os logs de execução, as comparações de arquivos e a
consulta ao CI revisados nesta revalidação. Os logs brutos e os registros privados
não são anexados ao repositório. Os modelos, renders e relatórios locais da
validação foram posteriormente movidos para a Lixeira por solicitação do usuário;
fontes, scripts, testes, documentação versionada e cena original foram preservados.
O descarte local não remove os testes reproduzíveis do repositório.

- As operações de nuvem das rodadas anteriores não foram repetidas nesta
  revalidação. Não houve consumo de créditos, instalação ou alteração de
  autenticação nesta verificação.
- O seletor nativo de estilos 2D via OAuth continua com a incompatibilidade
  documentada: duas submissões anteriores foram rejeitadas com código `1003`.
  Estilo descrito no prompt funcionou, mas não valida esse seletor. A causa interna
  do erro do serviço não foi demonstrada.
- A leitura remota de registros concluídos pelo Studio e a recuperação OAuth em
  cache são mecanismos distintos. Os testes não demonstram uma correção no
  gateway remoto nem recuperação universal de tarefas em processamento.
- A cobertura não é exaustiva: não abrange todas as combinações de parâmetros,
  instalações limpas, todos os sistemas/clientes, todos os formatos no serviço,
  impressão física ou bordado físico. Permanecem os
  [limites da validação ampliada](validation-options-2026-11-29.md#limites-explícitos).
