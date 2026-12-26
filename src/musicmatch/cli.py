"""Ponto de Entrada de Linha de Comando (CLI Bootstrap) do MusicMatch.

CONCEITO ARQUITETURAL DIDÁTICO:
--------------------------------
Nesta arquitetura refatorada, o 'cli.py' deixa de acumular lógica de formatação,
strings soltas de terminal ou loops infinitos com múltiplos 'if/elif'.

Ele passa a atuar como um 'Thin Bootstrap' (Inicializador Leve):
1. Configura o diagnóstico (ADR 0019): o log de desenvolvimento (arquivo texto) e o
   registro de Problemas (Issues) no banco do catálogo. Só o ponto de entrada faz isso,
   para que testes e uso como biblioteca nunca escrevam nos dados reais.
2. Instancia as dependências necessárias e inicializa o 'Harness'.
3. Inicia o ciclo com 'harness.start()' e, ao sair, grava os Problemas pendentes.

Before that, on a real first run (no key and no .env yet) it asks for the Gemini API key
(issue #32); 'musicmatch --setup' asks again, 'musicmatch --paths' shows where the
settings and data live (ADR 0022) and 'musicmatch --version' which copy is installed (#73).
"""

import argparse
import sys
from typing import Optional, Sequence

from musicmatch.build_info import describe_build
from musicmatch.config import APP_PATHS, settings
from musicmatch.diagnostics.logging_setup import configure_logging, log_unexpected
from musicmatch.harness import first_run
from musicmatch.harness.loop import Harness
from musicmatch.services.issues import configure_issue_reporter, shutdown_issue_reporter


def _parse_args(argv: Optional[Sequence[str]]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="musicmatch", description="MusicMatch: biblioteca musical local com agente de IA.")
    parser.add_argument("--setup", action="store_true", help="configura a chave da API Gemini e sai")
    parser.add_argument("--paths", action="store_true", help="mostra onde ficam a configuração e os dados e sai")
    parser.add_argument("--version", action="store_true", help="mostra a versão, de onde ela foi instalada e sai")
    return parser.parse_args(argv)


def _print_paths() -> None:
    mode = "checkout do código-fonte" if APP_PATHS.source_checkout else "instalação"
    print(f"Modo:          {mode}")
    print(f"Configuração:  {APP_PATHS.env_file}")
    print(f"Dados:         {APP_PATHS.data_dir}")
    print(f"Banco:         {settings.DATABASE_PATH}")
    print(f"Logs:          {settings.LOG_DIR}")


def main(argv: Optional[Sequence[str]] = None) -> None:
    """Função principal executada pelo comando de terminal 'musicmatch'."""
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    if args.version:
        print("\n".join(describe_build().lines()))
        return
    if args.paths:
        _print_paths()
        return
    if args.setup:
        first_run.run_setup()
        return
    if first_run.needs_first_run() and sys.stdin.isatty():
        first_run.run_setup()

    log_file = configure_logging()
    try:
        harness = Harness()
    except ValueError:
        # Erro de configuração inicial (ex: falta de chave no .env) já exibido pelo Harness
        sys.exit(1)
    except Exception as exc:
        ref = log_unexpected("MusicMatch failed to start", exc)
        print(f"❌ O MusicMatch não pôde iniciar. Detalhes em {log_file} (ref. {ref}).")
        sys.exit(1)

    exit_code = 0
    try:
        db_path = getattr(harness.db, "db_path", None)
        if isinstance(db_path, str) and db_path != ":memory:":
            configure_issue_reporter(db_path)
        harness.start()
        code = getattr(harness, "exit_code", 0)
        exit_code = code if isinstance(code, int) else 0
    except Exception as exc:  # outside every command's error boundary: the session cannot go on
        ref = log_unexpected("Unhandled error outside the command loop; shutting down", exc)
        print(f"\n⛔ O MusicMatch encontrou um erro inesperado e será encerrado. Detalhes em {log_file} (ref. {ref}).")
        exit_code = 1
    finally:
        shutdown_issue_reporter()  # persists issues still queued
    if exit_code:
        sys.exit(exit_code)


if __name__ == "__main__":
    main()
