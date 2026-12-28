#!/bin/zsh
# Builds the engine of Minsky 3.3.1 for the tests, as test-engine/minsky-3.3.1. The source goes in the folder given, or a temporary one.
# Needs Xcode's tools, Homebrew's boost, cairo, pango, librsvg, gsl and openssl, and libclipboard in ~/usr.
set -e
here=${0:a:h}
work=${1:-$(mktemp -d)}
echo "source and logs: $work"
git clone -q --depth 1 --branch 3.3.1 --recurse-submodules --shallow-submodules https://github.com/highperformancecoder/minsky.git $work/minsky
cd $work/minsky
patch -p1 < $here/changes.patch

# two things today's Homebrew and macOS no longer have
mkdir $work/stub
echo 'void mky_unused(void) {}' > $work/stub/s.c
echo 'void *TkMacOSXDrawableWindow(void *d) { return 0; }' > $work/stub/t.c
(cd $work/stub && cc -c s.c t.c && ar rcs libboost_system.a s.o)

export LIBRARY_PATH=$work/stub:/opt/homebrew/lib:$HOME/usr/lib
export CPATH=/opt/homebrew/include:$HOME/usr/include
echo "compiling; progress is in $work/build.log"
# the link at the end of make fails for want of the second stub, so it is done again below with it
make -k -j12 NOWERROR=1 HAVE_NODE=0 TK=1 AQUA=1 MAKEOVERRIDES="TK=1 AQUA=1 MAC_OSX_TK=1 FPIC=1 CLASSDESC=$PWD/ecolab/bin/classdesc EXTRA_FLAGS=-I$PWD/ecolab/include CPLUSPLUS=clang++" RESTService/minsky-RESTService > $work/build.log 2>&1 || true
link=$(grep -E '^clang\+\+ .*-o RESTService/minsky-RESTService( |$)' $work/build.log | tail -1)
[[ -n $link ]] || { echo "no link line in $work/build.log"; exit 1; }
eval "$link $work/stub/t.o -framework Tk -framework Tcl -framework AppKit -framework Foundation -framework CoreGraphics -lz"
mkdir -p $here/../test-engine
cp RESTService/minsky-RESTService $here/../test-engine/minsky-3.3.1
echo "made test-engine/minsky-3.3.1"
